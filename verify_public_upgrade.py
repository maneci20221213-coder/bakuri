"""Exercise the published upgrade through the actual installed Windows application."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import urlretrieve
from xml.etree import ElementTree

import win32con
import win32gui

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


def verify(repository, baseline, target):
    with tempfile.TemporaryDirectory(prefix="BakuriUpgrade-") as folder:
        folder = Path(folder)
        root = folder / "installation"
        setup = folder / "BakuriSetup.exe"
        urlretrieve(f"{repository}/releases/download/v{baseline}/BakuriSetup.exe", setup)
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
            for hwnd, title in visible_windows():
                print(f"Final window: {title}")
            if child.poll() is None:
                subprocess.run(
                    ["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True
                )
            subprocess.run(["taskkill", "/IM", exe.name, "/F"], capture_output=True)
            log = Path(os.environ["LOCALAPPDATA"]) / "Bakuri/errors.log"
            if log.exists():
                print(log.read_text(encoding="utf-8", errors="replace")[-16000:])
            update = root / "Update.exe"
            if update.exists():
                subprocess.run([str(update), "uninstall", "--silent"], timeout=60)


if __name__ == "__main__":
    verify(*sys.argv[1:])
