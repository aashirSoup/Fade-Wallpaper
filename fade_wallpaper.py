#!/usr/bin/env python3
"""
fade_wallpaper.py

Fades the desktop wallpaper to a new image on macOS.
Meant to be called from an Apple Shortcuts "Run Shell Script" action.

Two supported calling styles:

  1. Pass a single image directly (old behavior, still works):
     /path/python3 fade_wallpaper.py "/path/to/image.jpg" 0.67

  2. Pass a FOLDER (recommended -- fixes "picks the same wallpaper twice"):
     /path/python3 fade_wallpaper.py "/path/to/Wallpapers" 0.67
     The script will pick a random image from the folder, preferring ones
     that haven't been shown recently (a sliding history window, like
     Spotify's shuffle avoids repeats).

Requires: pyobjc-framework-Cocoa, pyobjc-framework-Quartz
Install with:
    pip3 install pyobjc-framework-Cocoa pyobjc-framework-Quartz --break-system-packages
"""

import sys
import os
import fcntl
import random
import subprocess
import time
import traceback
from datetime import datetime

LOG_PATH = "/tmp/fade_wallpaper.log"
LOCK_PATH = "/tmp/fade_wallpaper.lock"
HISTORY_PATH = "/tmp/fade_wallpaper_history.txt"

# Fraction of the folder that counts as "recently used" and gets excluded
# from the next pick -- a sliding window rather than just excluding the
# single last pick, so images stay out of rotation for longer (closer to
# how Spotify's shuffle avoids repeats).
HISTORY_WINDOW_FRACTION = 0.8
HISTORY_MAX_ENTRIES = 200  # hard cap so the history file never grows unbounded

# How long (seconds) a new invocation will politely wait for a currently
# running fade to finish, instead of immediately giving up. This is what
# makes rapid re-taps of the menu bar button queue up instead of silently
# doing nothing.
LOCK_WAIT_TIMEOUT = 2.5
LOCK_POLL_INTERVAL = 0.1

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".tiff", ".gif", ".bmp"}


def log(msg: str) -> None:
    with open(LOG_PATH, "a") as f:
        f.write(f"{datetime.now().isoformat()} | {msg}\n")


_lock_fd = None


def acquire_lock() -> bool:
    """
    Returns True if we got the lock and should proceed.

    Uses flock(2) on a fixed file, which the kernel guarantees is atomic
    (no race between "check if free" and "claim it" like a PID-file scheme
    would have) and which is released automatically by the OS if this
    process dies or is force-exited, so there's no stale-lock bookkeeping
    to do.

    If another instance is currently running, this WAITS (polling) for up
    to LOCK_WAIT_TIMEOUT seconds for it to finish, rather than bailing out
    instantly. A fade cycle normally finishes well within that window, so
    a quick double-tap on the menu bar button now queues up and still runs,
    instead of silently doing nothing.
    """
    global _lock_fd
    _lock_fd = os.open(LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o644)

    waited = 0.0
    while True:
        try:
            fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if waited == 0.0:
                log("lock held by a live run -- waiting for it to finish")
            if waited >= LOCK_WAIT_TIMEOUT:
                log(f"lock still held after {LOCK_WAIT_TIMEOUT}s -- giving up this run")
                os.close(_lock_fd)
                _lock_fd = None
                return False
            time.sleep(LOCK_POLL_INTERVAL)
            waited += LOCK_POLL_INTERVAL


def release_lock() -> None:
    global _lock_fd
    if _lock_fd is not None:
        fcntl.flock(_lock_fd, fcntl.LOCK_UN)
        os.close(_lock_fd)
        _lock_fd = None


def _read_history() -> list:
    try:
        with open(HISTORY_PATH) as f:
            return [line.strip() for line in f if line.strip()]
    except OSError:
        return []


def _append_to_history(path: str) -> None:
    history = _read_history()
    history.append(path)
    history = history[-HISTORY_MAX_ENTRIES:]
    try:
        with open(HISTORY_PATH, "w") as f:
            f.write("\n".join(history) + "\n")
    except OSError:
        pass


def resolve_image_path(arg: str) -> str:
    """
    If `arg` is a folder, pick a random image inside it, preferring ones
    that haven't shown up in the recent history (so back-to-back taps
    can't silently reselect the wallpaper you're already looking at, and
    images stay out of rotation for a while after being shown).
    If `arg` is already a file, just use it as-is (old behavior).
    """
    if os.path.isfile(arg):
        return arg

    if not os.path.isdir(arg):
        log(f"ERROR: path is neither a file nor a folder: {arg}")
        return arg  # let the caller's NSImage load fail loudly with a clear log line

    candidates = [
        os.path.join(arg, name)
        for name in os.listdir(arg)
        if os.path.splitext(name)[1].lower() in IMAGE_EXTENSIONS
    ]

    if not candidates:
        log(f"ERROR: no images found in folder: {arg}")
        return arg

    # Never exclude the whole pool -- always leave at least one candidate
    # eligible even for a small folder.
    window = max(1, min(len(candidates) - 1, round(len(candidates) * HISTORY_WINDOW_FRACTION)))
    history = _read_history()
    recently_used = set(history[-window:])
    pool = [c for c in candidates if c not in recently_used] or candidates
    choice = random.choice(pool)
    log(f"folder mode: picked {choice!r} (window={window}, pool size {len(pool)}/{len(candidates)})")
    return choice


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
    """
    src_size = image.size()
    target_w, target_h = target_size.width, target_size.height
    src_w, src_h = src_size.width, src_size.height

    target_aspect = target_w / target_h
    src_aspect = src_w / src_h

    if src_aspect > target_aspect:
        crop_w = src_h * target_aspect
        crop_x = (src_w - crop_w) / 2.0
        crop_rect = NSMakeRect(crop_x, 0, crop_w, src_h)
    else:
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
        _append_to_history(image_path)


def main() -> None:
    log(f"received argv: {sys.argv!r}")

    if len(sys.argv) < 2 or not sys.argv[1].strip():
        log("ERROR: no image/folder path received -- exiting")
        print("Usage: fade_wallpaper.py <image_or_folder_path> [duration_seconds]")
        sys.exit(1)

    if not acquire_lock():
        # A fade was already running and stayed busy past our wait window --
        # exit quietly rather than colliding with it.
        return

    raw_arg = sys.argv[1]
    duration = float(sys.argv[2]) if len(sys.argv) > 2 else 0.6

    image_path = resolve_image_path(raw_arg)

    app = NSApplication.sharedApplication()

    screen = NSScreen.mainScreen()
    frame = screen.frame()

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
    image_view.setImageScaling_(NSImageScaleAxesIndependently)

    window.setContentView_(image_view)
    window.orderFrontRegardless()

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
