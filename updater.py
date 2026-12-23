"""Consent-only Velopack updates. Network activity only on explicit UI entry."""

import json, threading, time
from pathlib import Path
from urllib.parse import urlparse
from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QCheckBox, QDialogButtonBox, QMessageBox
from user_messages import friendly_error, log_error

PRIMARY_CHECK_TIMEOUT_MS = 12_000
CHECK_TIMEOUT_MS = 25_000
MAX_CHECK_WORKERS = 2


def config_path():
    import sys

    return (
        Path(sys.executable).with_name("update-config.json")
        if getattr(sys, "frozen", False)
        else Path(__file__).with_name("update-config.json")
    )


def feed_url():
    data = json.loads(config_path().read_text(encoding="utf-8-sig"))
    url = data.get("url", "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("업데이트 주소는 인증정보 없는 HTTPS 주소여야 합니다.")
    kind = data.get("source", "http")
    if kind not in {"github", "http"}:
        raise ValueError("지원하지 않는 업데이트 배포 방식입니다.")
    if kind == "github" and (
        parsed.netloc != "github.com" or len(parsed.path.strip("/").split("/")) != 2
    ):
        raise ValueError("GitHub 업데이트 주소는 저장소 주소여야 합니다.")
    return url.rstrip("/")


def make_update_manager(url, *, standard_https=False):
    import velopack

    data = json.loads(config_path().read_text(encoding="utf-8-sig"))
    if data.get("source", "http") == "github":
        # Public repository: never embed a GitHub token in the distributed app.
        from update_source import PublicReleaseManager

        return PublicReleaseManager(url, standard_https=standard_https)
    return velopack.UpdateManager(url)


class UpdatePrompt(QDialog):
    def __init__(self, version, parent=None):
        super().__init__(parent)
        self.setWindowTitle("바꾸리 업데이트")
        self.setMinimumWidth(390)
        layout = QVBoxLayout(self)
        label = QLabel(
            f"새 버전 {version}이 있습니다.\n지금 다운로드하고 설치할까요?\n설치 시 바꾸리가 종료된 뒤 다시 실행됩니다."
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        self.skip = QCheckBox("이 버전 건너뛰기")
        layout.addWidget(self.skip)
        buttons = QDialogButtonBox()
        self.install = buttons.addButton("업데이트", QDialogButtonBox.AcceptRole)
        buttons.addButton("나중에", QDialogButtonBox.RejectRole)
        self.skip.toggled.connect(lambda checked: self.install.setEnabled(not checked))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class UpdateController(QObject):
    check_finished = Signal(object, object, str)
    failed = Signal(str)
    downloaded = Signal(object)

    def __init__(self, window, settings, manager_factory=None, disabled=False):
        super().__init__(window)
        self.window = window
        self.settings = settings
        self.factory = manager_factory
        self.pending = None
        self.deferred = None
        self.reason = None
        self.prompting = False
        self.resume_timer = QTimer(self)
        self.resume_timer.setInterval(500)
        self.resume_timer.timeout.connect(self.resume)
        self.check_timer = QTimer(self)
        self.check_timer.setSingleShot(True)
        self.check_timer.setInterval(CHECK_TIMEOUT_MS)
        self.check_timer.timeout.connect(self.on_check_timeout)
        self.disabled = disabled
        self.active_check = None
        self.running_checks = set()
        self.retry_with_standard_https = False
        self.installing = False
        self.offered = set()
        self.worker = None
        self.last_check = None
        self.check_finished.connect(self.on_check_finished)
        self.failed.connect(self.on_failed)
        self.downloaded.connect(self.on_downloaded)

    @property
    def checking(self):
        return self.active_check is not None

    def request(self, reason):
        if self.disabled or reason not in {"direct", "expanded", "tray", "manual"}:
            return
        if self.installing or self.prompting:
            return
        if self.checking:
            if reason == "manual":
                self.reason = reason
                self.window.status.setText("새 버전을 확인하고 있습니다…")
            return
        if self.window.busy or not self.window.isVisible():
            if self.deferred != "manual":
                self.deferred = reason
            self.resume_timer.start()
            return
        self.reason = reason
        self.offered.clear()
        if self.pending is not None:
            if reason == "manual" or (
                self.last_check is not None and time.monotonic() - self.last_check > 300
            ):
                self.pending = None
                self.resume_timer.stop()
            else:
                result, self.pending = self.pending, None
                self.deferred = None
                self.resume_timer.stop()
                self.on_checked(result)
                return
        now = time.monotonic()
        # Direct opens, tray opens and manual checks are explicit retries.
        if reason == "expanded" and self.last_check is not None and now - self.last_check < 300:
            return
        if len(self.running_checks) >= MAX_CHECK_WORKERS:
            if reason == "manual":
                self.window.status.setText(
                    "새 버전 확인이 지연되고 있습니다. 바꾸리를 완전히 종료한 뒤 다시 실행해 주세요."
                )
            return
        self.deferred = None
        self.resume_timer.stop()
        self.last_check = now
        self._start_check(self.retry_with_standard_https)

    def _start_check(self, standard_https):
        token = object()
        self.active_check = token
        self.running_checks.add(token)
        if self.reason == "manual":
            self.window.status.setText("새 버전을 확인하고 있습니다…")

        def work():
            try:
                url = feed_url()
                result = None
                if url:
                    manager = (
                        self.factory(url)
                        if self.factory is not None
                        else make_update_manager(url, standard_https=standard_https)
                    )
                    info = manager.check_for_updates()
                    if info:
                        result = (manager, info)
            except Exception as exc:
                self.check_finished.emit(token, None, friendly_error(exc, "update_check"))
            else:
                self.check_finished.emit(token, result, "")

        self.worker = threading.Thread(target=work, daemon=True)
        timeout = (
            CHECK_TIMEOUT_MS
            if standard_https or self.factory is not None
            else PRIMARY_CHECK_TIMEOUT_MS
        )
        self.check_timer.start(timeout)
        self.worker.start()

    def on_check_finished(self, token, result, error):
        self.running_checks.discard(token)
        if token is not self.active_check:
            return
        self.active_check = None
        self.check_timer.stop()
        if not error:
            self.retry_with_standard_https = False
            self.on_checked(result)
        elif self.reason == "manual":
            self.window.status.setText(error)

    def on_check_timeout(self):
        if not self.checking:
            return
        # A stalled network call may still return. Its result must not interrupt a retry.
        self.active_check = None
        log_error(TimeoutError("Update check deadline exceeded"), "update_check")
        if (
            not self.retry_with_standard_https
            and self.factory is None
            and len(self.running_checks) < MAX_CHECK_WORKERS
        ):
            self.retry_with_standard_https = True
            self._start_check(standard_https=True)
            return
        self.retry_with_standard_https = True
        if self.reason == "manual":
            self.window.status.setText(
                "새 버전 확인 시간이 초과됐습니다. ‘업데이트 확인’을 눌러 다시 시도해 주세요."
            )

    def on_checked(self, result):
        if not result:
            if self.reason == "manual":
                self.window.status.setText("현재 사용할 수 있는 새 버전이 없습니다.")
            return
        if self.window.busy or not self.window.isVisible():
            self.pending = result
            self.resume_timer.start()
            return
        self.deferred = None
        self.resume_timer.stop()
        manager, info = result
        version = str(info.TargetFullRelease.Version)
        if self.reason == "manual":
            self.window.status.setText(f"새 버전 {version}이 있습니다.")
        if version in self.offered or (
            self.reason != "manual" and version == self.settings.value("update_skipped_version", "")
        ):
            return
        self.offered.add(version)
        self.prompting = True
        try:
            dialog = UpdatePrompt(version, self.window)
            accepted = dialog.exec() == QDialog.Accepted
        finally:
            self.prompting = False
        if dialog.skip.isChecked():
            self.settings.setValue("update_skipped_version", version)
            self.settings.sync()
            return
        if not accepted or self.window.busy:
            return
        self.settings.remove("update_skipped_version")
        self.installing = True
        self.window.setEnabled(False)
        self.window.status.setText("업데이트 다운로드 중 · 완료 후 다시 실행합니다.")

        def download():
            try:
                manager.download_updates(info)
                self.downloaded.emit((manager, info))
            except Exception as exc:
                self.failed.emit(friendly_error(exc, "update_download"))

        self.worker = threading.Thread(target=download, daemon=True)
        self.worker.start()

    def resume(self):
        if self.installing:
            self.resume_timer.stop()
            return
        if self.checking or self.window.busy or not self.window.isVisible():
            return
        if self.pending is not None:
            result, self.pending = self.pending, None
            self.deferred = None
            self.resume_timer.stop()
            self.on_checked(result)
        elif self.deferred is not None:
            reason, self.deferred = self.deferred, None
            self.resume_timer.stop()
            self.request(reason)
        else:
            self.resume_timer.stop()

    def on_downloaded(self, result):
        manager, info = result
        try:
            # Main UI thread, after all conversion work has been excluded.
            manager.apply_updates_and_restart(info)
            from PySide6.QtWidgets import QApplication

            QApplication.quit()
        except Exception as exc:
            self.on_failed(friendly_error(exc, "update_install"))

    def on_failed(self, text):
        was_installing = self.installing
        self.installing = False
        if not was_installing:
            return
        self.window.setEnabled(True)
        text = friendly_error(text, "update_install")
        self.window.status.setText(text)
        if was_installing:
            QMessageBox.warning(self.window, "업데이트를 완료하지 못했어요", text)
