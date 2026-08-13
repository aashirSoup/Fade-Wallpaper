#!/usr/bin/env python3
"""
fade_wallpaper.py

Fades the desktop wallpaper to a new image on macOS.
Meant to be called from an Apple Shortcuts "Run Shell Script" action:

    /usr/bin/python3 /path/to/fade_wallpaper.py "/path/to/new_image.jpg" 0.6

Argument 1: absolute path to the new wallpaper image
Argument 2 (optional): fade duration in seconds (default 0.6)

Requires: pyobjc-framework-Cocoa, pyobjc-framework-Quartz
Install with:
    pip3 install pyobjc-framework-Cocoa pyobjc-framework-Quartz --break-system-packages
"""

import sys
import os
import subprocess
import traceback
from datetime import datetime

LOG_PATH = "/tmp/fade_wallpaper.log"
LOCK_PATH = "/tmp/fade_wallpaper.lock"


def log(msg: str) -> None:
    with open(LOG_PATH, "a") as f:
        f.write(f"{datetime.now().isoformat()} | {msg}\n")


def _pid_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)  # signal 0: doesn't actually send anything, just checks
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # process exists, just owned by someone else
    return True


def acquire_lock() -> bool:
    """
    Returns True if we got the lock and should proceed.
    Returns False if another instance is genuinely still running.
    A lock file left behind by a crashed/killed prior run (whose PID is no
    longer alive) is treated as stale and cleared automatically.
    """
    if os.path.exists(LOCK_PATH):
        try:
            with open(LOCK_PATH) as f:
                old_pid = int(f.read().strip())
        except (ValueError, OSError):
            old_pid = None

        if old_pid is not None and _pid_is_alive(old_pid):
            log(f"lock held by live pid {old_pid} -- skipping this run")
            return False

        log(f"found stale lock (pid {old_pid} not running) -- clearing it")
        os.remove(LOCK_PATH)

    with open(LOCK_PATH, "w") as f:
        f.write(str(os.getpid()))
    return True


def release_lock() -> None:
    try:
        with open(LOCK_PATH) as f:
            owner_pid = int(f.read().strip())
        if owner_pid == os.getpid():
            os.remove(LOCK_PATH)
    except (ValueError, OSError):
        pass


import objc
from AppKit import (
    NSApplication,
    NSWindow,
    NSImageView,
    NSImage,
    NSBackingStoreBuffered,
    NSWindowStyleMaskBorderless,
    NSScreen,
    NSAnimationContext,
    NSColor,
    NSImageScaleAxesIndependently,
    NSCompositingOperationCopy,
    NSMakeRect,
    NSMakeSize,
)
from Quartz import CGWindowLevelForKey, kCGDesktopWindowLevelKey
from PyObjCTools import AppHelper


def crop_to_fill(image: "NSImage", target_size) -> "NSImage":
    """
    Return a new NSImage of exactly target_size, cropped (not letterboxed)
    from the source image -- matching macOS's "Fill Screen" wallpaper mode.
    Done entirely with plain NSImage drawing (lockFocus/drawInRect), which
    is a much more stable path in PyObjC than handing raw CGImageRefs to a
    CALayer's .contents directly.
    """
    src_size = image.size()
    target_w, target_h = target_size.width, target_size.height
    src_w, src_h = src_size.width, src_size.height

    target_aspect = target_w / target_h
    src_aspect = src_w / src_h

    if src_aspect > target_aspect:
        # Source is relatively wider than the screen -- crop left/right.
        crop_w = src_h * target_aspect
        crop_x = (src_w - crop_w) / 2.0
        crop_rect = NSMakeRect(crop_x, 0, crop_w, src_h)
    else:
        # Source is relatively taller than the screen -- crop top/bottom.
        crop_h = src_w / target_aspect
        crop_y = (src_h - crop_h) / 2.0
        crop_rect = NSMakeRect(0, crop_y, src_w, crop_h)

    new_image = NSImage.alloc().initWithSize_(target_size)
    new_image.lockFocus()
    image.drawInRect_fromRect_operation_fraction_(
        NSMakeRect(0, 0, target_w, target_h),
        crop_rect,
        NSCompositingOperationCopy,
        1.0,
    )
    new_image.unlockFocus()
    return new_image


def _escape_for_applescript(path: str) -> str:
    """
    Make a path safe to embed inside an AppleScript double-quoted string.
    AppleScript strings only need backslashes and double-quotes escaped --
    this neutralizes stray backslashes (e.g. from shell over-escaping) and
    any literal quote characters in the filename.
    """
    return path.replace("\\", "\\\\").replace('"', '\\"')


def set_real_wallpaper(image_path: str) -> None:
    """Actually swap the desktop picture, done silently behind the curtain."""
    safe_path = _escape_for_applescript(image_path)
    script = f'''
    tell application "System Events"
        set thePath to POSIX file "{safe_path}"
        repeat with d in desktops
            set picture of d to thePath
        end repeat
    end tell
    '''
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        log(f"osascript failed (code {result.returncode}): {result.stderr.strip()}")
        sys.stderr.write(f"[fade_wallpaper] osascript failed (code {result.returncode}): "
                          f"{result.stderr.strip()}\n")
    else:
        log(f"osascript succeeded for path: {image_path}")


def main() -> None:
    log(f"received argv: {sys.argv!r}")

    if not acquire_lock():
        # Another fade is already in progress -- just exit quietly rather
        # than colliding with it (this is what makes rapid re-triggering
        # safe instead of crash-prone).
        return

    if len(sys.argv) < 2 or not sys.argv[1].strip():
        log("ERROR: no image path received -- exiting")
        print("Usage: fade_wallpaper.py <image_path> [duration_seconds]")
        release_lock()
        sys.exit(1)

    image_path = sys.argv[1]
    duration = float(sys.argv[2]) if len(sys.argv) > 2 else 0.6

    app = NSApplication.sharedApplication()

    screen = NSScreen.mainScreen()
    frame = screen.frame()

    # The "curtain" window, sitting at exactly the same layer as the desktop
    # picture itself (kCGDesktopWindowLevel). This means it will only ever
    # cover the desktop background -- never your open app windows.
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False
    )
    window.setLevel_(CGWindowLevelForKey(kCGDesktopWindowLevelKey) + 1)
    window.setOpaque_(False)
    window.setBackgroundColor_(NSColor.clearColor())
    window.setIgnoresMouseEvents_(True)
    window.setAlphaValue_(0.0)

    image = NSImage.alloc().initWithContentsOfFile_(image_path)
    if image is None:
        log(f"ERROR: could not load image at {image_path}")
        release_lock()
        sys.exit(1)

    cropped_image = crop_to_fill(image, frame.size)

    image_view = NSImageView.alloc().initWithFrame_(frame)
    image_view.setImage_(cropped_image)
    # Image is already cropped to the exact target aspect ratio and size,
    # so stretching it axis-independently to fill the view causes no
    # distortion -- it's a 1:1 fit at this point.
    image_view.setImageScaling_(NSImageScaleAxesIndependently)

    window.setContentView_(image_view)
    window.orderFrontRegardless()

    # Safety net: if the event loop somehow never stops cleanly, force-exit
    # a bit after the fade should have finished, rather than hanging forever.
    def _hard_exit():
        release_lock()
        os._exit(0)

    AppHelper.callLater(duration * 2 + 3.25, _hard_exit)

    def fade_out_and_quit():
        NSAnimationContext.beginGrouping()
        ctx = NSAnimationContext.currentContext()
        ctx.setDuration_(duration)

        def _finish():
            release_lock()
            AppHelper.stopEventLoop()

        ctx.setCompletionHandler_(lambda: AppHelper.callLater(0.05, _finish))
        window.animator().setAlphaValue_(0.0)
        NSAnimationContext.endGrouping()

    def swap_then_fade_out():
        set_real_wallpaper(image_path)
        # Small buffer so the real desktop repaint (handled by a separate
        # background process) has time to actually finish while it's still
        # fully hidden behind our opaque curtain -- otherwise the fade-out
        # can start a beat before the repaint catches up, causing a brief
        # flash of the old wallpaper right at the end.
        AppHelper.callLater(0.25, fade_out_and_quit)

    NSAnimationContext.beginGrouping()
    ctx = NSAnimationContext.currentContext()
    ctx.setDuration_(duration)
    ctx.setCompletionHandler_(lambda: AppHelper.callLater(0.02, swap_then_fade_out))
    window.animator().setAlphaValue_(1.0)
    NSAnimationContext.endGrouping()

    AppHelper.runEventLoop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log("UNHANDLED EXCEPTION:\n" + traceback.format_exc())
        raise
