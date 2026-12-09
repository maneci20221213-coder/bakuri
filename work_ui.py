"""Compression controls, completion details, and transparent job percentage UI."""

from pathlib import Path
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QVBoxLayout,
    QFormLayout,
    QComboBox,
    QDoubleSpinBox,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
)
from bakuri.compression.profiles import RATIO_PROFILES
from theme import stylesheet


def add_hwpx_layouts(combo, settings):
    from bakuri.application.settings import hwpx_image_mode

    for label, mode in (
        ("표 배경으로 채우기", "background"),
        ("표 안에 이미지 넣기", "inline"),
        ("사진대지 1줄", "photo_sheet_1"),
        ("사진대지 2줄", "photo_sheet_2"),
    ):
        combo.addItem(label, mode)
    combo.setCurrentIndex(combo.findData(hwpx_image_mode(settings)))


def add_profiles(combo):
    for value, settings in RATIO_PROFILES.items():
        combo.addItem(settings["label"], value)


def read_options(settings):
    from bakuri.application.settings import compression_options

    return compression_options(settings).as_kwargs()


class CompressionDialog(QDialog):
    def __init__(self, settings, parent=None, *, target_selected=False):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("용량 축소")
        self.setStyleSheet(stylesheet())
        self.setMinimumWidth(400)
        form = QFormLayout(self)
        self.mode = QComboBox()
        self.mode.addItem("해상도 비율", "ratio")
        self.mode.addItem("목표 용량", "target")
        form.addRow("축소 기준", self.mode)
        self.profile = QComboBox()
        add_profiles(self.profile)
        options = read_options(settings)
        self.profile.setCurrentIndex(self.profile.findData(options["profile"]))
        form.addRow("해상도 축소", self.profile)
        self.preset = QComboBox()
        for size in (1, 5, 10):
            self.preset.addItem(f"{size} MB 이하", size)
        self.preset.addItem("직접 입력", None)
        form.addRow("파일별 목표", self.preset)
        self.target = QDoubleSpinBox()
        self.target.setDecimals(2)
        self.target.setRange(0.01, 10_000)
        self.target.setSuffix(" MB 이하")
        self.target.setValue(
            settings.value("compress_target_bytes", 5_000_000, type=int) / 1_000_000
        )
        preset = self.preset.findData(self.target.value())
        self.preset.setCurrentIndex(preset if preset >= 0 else self.preset.count() - 1)
        form.addRow("직접 입력", self.target)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setMaximumWidth(430)
        form.addRow(self.hint)
        self.profile.currentIndexChanged.connect(self.update_hint)
        self.protect = QCheckBox("글자 보호 강화 · 이미지 해상도 유지")
        self.protect.setChecked(options["protect_text"])
        form.addRow(self.protect)
        self.strip = QCheckBox("위치정보 등 메타데이터 삭제")
        self.strip.setChecked(options["strip_metadata"])
        form.addRow(self.strip)
        note = QLabel(
            "원본은 보존하며 파일명 뒤에 _용량축소를 붙입니다. 사진은 JPEG로 저장될 수 있고, 투명 이미지는 투명도를 유지합니다."
        )
        note.setWordWrap(True)
        note.setMaximumWidth(430)
        form.addRow(note)
        buttons = QDialogButtonBox()
        buttons.addButton("용량 축소 시작", QDialogButtonBox.AcceptRole)
        buttons.addButton("취소", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.form = form
        self.mode.setCurrentIndex(int(target_selected or options["target_bytes"] is not None))
        self.mode.currentIndexChanged.connect(self.update_mode)
        self.preset.currentIndexChanged.connect(self.update_mode)
        self.update_mode()

    def update_mode(self):
        target_mode = self.mode.currentData() == "target"
        self.form.setRowVisible(self.profile, not target_mode)
        self.form.setRowVisible(self.preset, target_mode)
        self.form.setRowVisible(self.target, target_mode and self.preset.currentData() is None)
        self.update_hint()

    def update_hint(self):
        if self.mode.currentData() == "target":
            self.hint.setText(
                "파일마다 목표 용량을 적용합니다. 이미지 여러 장은 가로·세로에 같은 "
                "축소율을 적용해 원본끼리의 크기 차이를 유지합니다."
            )
            return
        ratio = RATIO_PROFILES[self.profile.currentData()]["ratio"]
        self.hint.setText(
            f"가로·세로를 각각 원본의 {ratio:.0%}로 줄입니다. 예: 4000×3000 → {round(4000*ratio)}×{round(3000*ratio)}. PDF는 내부 이미지에 적용하며 글자·도형·용지 크기는 유지합니다. 파일 용량이 줄어드는 정도는 파일마다 다릅니다. 작은 글자는 흐려질 수 있습니다."
        )

    def options(self):
        size = self.preset.currentData() or self.target.value()
        return dict(
            profile=self.profile.currentData(),
            protect_text=self.protect.isChecked(),
            strip_metadata=self.strip.isChecked(),
            target_bytes=round(size * 1_000_000) if self.mode.currentData() == "target" else None,
        )

    def save(self):
        options = self.options()
        s = self.settings
        s.setValue("compress_profile", options["profile"])
        s.setValue("compress_protect", options["protect_text"])
        s.setValue("compress_strip", options["strip_metadata"])
        if options["target_bytes"] is not None:
            s.setValue("compress_target_bytes", options["target_bytes"])
        s.setValue("compress_mode", self.mode.currentData())
        s.sync()
        self.accept()


def size_text(value):
    return f"{value/1_000_000:.2f} MB" if value >= 1_000_000 else f"{value/1000:.1f} KB"


class CompressionResults(QDialog):
    def __init__(self, rows, parent=None, retry=None):
        super().__init__(parent)
        self.setWindowTitle("용량 축소 결과")
        self.resize(820, 400)
        self.setStyleSheet(stylesheet())
        layout = QVBoxLayout(self)
        self.table = QTableWidget(len(rows), 5)
        self.table.setHorizontalHeaderLabels(["파일명", "변경 전", "변경 후", "절감", "결과"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        for index, row in enumerate(rows):
            reduction = (1 - row["after"] / row["before"]) * 100 if row["before"] else 0
            values = [
                Path(row["source"]).name,
                size_text(row["before"]),
                (
                    ("가능 " + size_text(row["candidate_size"]))
                    if row.get("candidate_size")
                    else size_text(row["after"])
                ),
                f"{reduction:.1f}%",
                row["status"],
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(row["detail"])
                self.table.setItem(index, column, item)
            self.table.item(index, 0).setData(Qt.UserRole, row.get("output") or row["source"])
        self.table.cellDoubleClicked.connect(self.open_folder)
        layout.addWidget(self.table)
        hint = QLabel(
            "결과에 마우스를 올리면 상세 이유를 볼 수 있습니다. 행을 두 번 클릭하면 저장 폴더를 엽니다."
        )
        layout.addWidget(hint)
        if retry and any(row["status"] == "목표 미달" for row in rows):
            buttons = QDialogButtonBox()
            save = buttons.addButton("현재 가능한 용량으로 저장", QDialogButtonBox.ActionRole)
            save.setEnabled(any(row.get("candidate_size") for row in rows))
            more = buttons.addButton("화질을 낮춰 더 줄이기", QDialogButtonBox.ActionRole)
            save.clicked.connect(lambda: self.retry(retry, False))
            more.clicked.connect(lambda: self.retry(retry, True))
            layout.addWidget(buttons)
        close = QPushButton("닫기")
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignRight)

    def retry(self, callback, intensive):
        self.accept()
        callback(intensive)

    def open_folder(self, row, column):
        path = Path(self.table.item(row, 0).data(Qt.UserRole))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
