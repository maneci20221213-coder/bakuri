"""Exercise the published upgrade through the actual installed Windows application."""

import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from xml.etree import ElementTree

import win32api
import win32con
import win32gui
import win32process

from update_source import verify_file
from verify_update_ui import visible_windows, wait_prompt


def installed_version(root):
    try:
        manifest = ElementTree.parse(root / "current/sq.version")
    except (OSError, ElementTree.ParseError):
        return None
    return next(
        (node.text for node in manifest.iter() if node.tag.rsplit("}", 1)[-1] == "version"),
        None,
    )


def download_installer(repository, version, destination):
    release = f"{repository}/releases/download/v{version}"
    with urlopen(f"{release}/bakuri-installer.txt", timeout=30) as response:
        published_version, size, digest = response.read(512).decode("utf-8-sig").splitlines()
    if published_version != version:
        raise ValueError("Published installer manifest version mismatch")
    with urlopen(f"{release}/BakuriSetup.exe", timeout=30) as response:
        with destination.open("wb") as stream:
            shutil.copyfileobj(response, stream)
    verify_file(destination, int(size), digest)


def close_installed_app(executable, original):
    if original is not None and original.poll() is None:
        original.kill()
        original.wait(timeout=20)
    for hwnd, _ in visible_windows():
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        try:
            process = win32api.OpenProcess(
                win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ, False, pid
            )
            try:
                image = Path(win32process.GetModuleFileNameEx(process, 0))
            finally:
                process.Close()
        except win32gui.error:
            continue
        if image == executable:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], check=True, timeout=20)


def verify(repository, baseline, target):
    # The isolated Windows runner can briefly retain a handle after Update.exe exits.
    with tempfile.TemporaryDirectory(prefix="BakuriUpgrade-", ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        root = folder / "installation"
        setup = folder / "BakuriSetup.exe"
        download_installer(repository, baseline, setup)
        command = [str(setup), "--silent", "--desktop-shortcut=0", "--installto", str(root)]
        subprocess.run(command, check=True, timeout=180)
        assert installed_version(root) == baseline
        exe = root / "current/BakuriFileConverter.exe"
        env = dict(os.environ, QT_QPA_PLATFORM="windows", BAKURI_DISABLE_SHELL_INTEGRATION="1")
        child = subprocess.Popen([str(exe)], env=env)
        try:
            prompt = wait_prompt("public-upgrade-prompt", folder)
            win32gui.PostMessage(prompt, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0x001C0001)
            win32gui.PostMessage(prompt, win32con.WM_KEYUP, win32con.VK_RETURN, 0xC01C0001)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if installed_version(root) == target and any(
                    target in title for _, title in visible_windows()
                ):
                    print(f"Published installer upgraded and restarted: {baseline} -> {target}")
                    return
                time.sleep(0.5)
            raise RuntimeError(
                f"Upgrade did not restart into {target}. Installed: {installed_version(root)}. "
                f"Windows: {visible_windows()}. Original app exit: {child.poll()}."
            )
        finally:
            close_installed_app(exe, child)
            log = Path(os.environ["LOCALAPPDATA"]) / "Bakuri/errors.log"
            if log.exists():
                print(log.read_text(encoding="utf-8", errors="replace")[-16000:])
            update = root / "Update.exe"
            if update.exists():
                subprocess.run([str(update), "uninstall", "--silent"], check=True, timeout=60)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    verify(*sys.argv[1:])
