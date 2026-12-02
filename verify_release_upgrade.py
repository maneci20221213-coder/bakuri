"""Exercise an upgrade of two publicly released installers on the Windows runner."""

from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import win32api
import win32con
import win32gui
import win32process


def installed_version(root):
    try:
        xml = ET.parse(root / "current" / "sq.version")
    except (OSError, ET.ParseError):
        return None
    return next(child.text for child in xml.iter() if child.tag.rsplit("}", 1)[-1] == "version")


def windows():
    visible = {}

    def visit(hwnd, _):
        title = win32gui.GetWindowText(hwnd)
        if win32gui.IsWindowVisible(hwnd) and "바꾸리" in title:
            visible[hwnd] = (title, win32process.GetWindowThreadProcessId(hwnd)[1])

    win32gui.EnumWindows(visit, None)
    return visible


def wait_for(description, action, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = action()
        if found:
            return found
        time.sleep(0.3)
    raise RuntimeError(f"Timed out waiting for {description}; visible windows: {windows()}")


def accept_update(hwnd):
    try:
        win32gui.SetForegroundWindow(hwnd)
    except win32gui.error:
        pass
    if win32gui.GetForegroundWindow() == hwnd:
        win32api.keybd_event(win32con.VK_RETURN, 0, 0, 0)
        win32api.keybd_event(win32con.VK_RETURN, 0, win32con.KEYEVENTF_KEYUP, 0)
    else:
        from win32con import WM_KEYDOWN, WM_KEYUP

        win32gui.PostMessage(hwnd, WM_KEYDOWN, win32con.VK_RETURN, 1)
        win32gui.PostMessage(hwnd, WM_KEYUP, win32con.VK_RETURN, 0xC0000001)


def verify(root, old, new):
    assert installed_version(root) == old, installed_version(root)
    exe = root / "current" / "BakuriFileConverter.exe"
    first = subprocess.Popen([str(exe)])
    prompt = wait_for(
        f"{old} update prompt",
        lambda: next((handle for handle, v in windows().items() if v == ("바꾸리 업데이트", first.pid)), None),
        90,
    )
    print(f"Published {old} displayed its update prompt", flush=True)
    accept_update(prompt)
    wait_for("update prompt closing after approval", lambda: not win32gui.IsWindowVisible(prompt), 15)
    print("Update prompt accepted", flush=True)

    def updated_window():
        visible = windows()
        failed = next((title for title, _ in visible.values() if "업데이트를 완료하지 못했어요" in title), None)
        if failed:
            raise RuntimeError(f"Updater reported failure: {failed}")
        return next(
            (pid for title, pid in visible.values() if title == f"바꾸리 파일 변환기 {new}" and pid != first.pid),
            None,
        )

    new_pid = wait_for(f"{new} to relaunch after update", updated_window, 330)
    assert installed_version(root) == new, installed_version(root)
    old_exit = first.poll()
    assert old_exit is not None, "The old application is still running"
    if old_exit:
        print(f"Old application exit code after handing off to the updater: 0x{old_exit & 0xFFFFFFFF:08X}")
    print(f"Verified {old} -> {new}: package applied and app relaunched as PID {new_pid}.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
