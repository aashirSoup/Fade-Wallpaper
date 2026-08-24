# Fade Wallpaper

Crossfades the macOS desktop wallpaper to a new image instead of the
instant swap you get from just calling `System Events`. Meant to be
triggered from an Apple Shortcut (e.g. a menu bar shortcut button).

## Requirements

```
pip3 install pyobjc-framework-Cocoa pyobjc-framework-Quartz --break-system-packages
```

## Usage

```
python3 fade_wallpaper.py <image_or_folder_path> [duration_seconds]
```

- **Argument 1** — either:
  - an absolute path to a single image, which is always used as-is, or
  - an absolute path to a **folder** of images (recommended), in which case
    the script picks a random image from it each run, excluding whichever
    image it used last time (so two runs in a row can't reselect the
    wallpaper you're already looking at).
- **Argument 2** (optional) — fade duration in seconds. Default `0.6`.

## Apple Shortcuts setup

Create a shortcut with a single **Run Shell Script** action:

```
/path/to/python3 /path/to/fade_wallpaper.py "/path/to/Wallpapers" arg2
```

- **Input:** Nothing
- **Shell:** zsh (or whichever you use)

Pass the wallpaper _folder_ path directly, hardcoded in the command. Don't
route it through a "Get Contents of Folder" action piped in as `$1` —
Shortcuts passes list input to a shell script as separate positional
arguments (`$1`, `$2`, ...) in a fixed order, so the script would only ever
see the same first file every time and never get a chance to randomize.
Passing the folder path itself lets the script do its own random pick
(and last-image exclusion) internally.

## How it works

1. A borderless, click-through window is placed at the desktop picture's
   window level and faded in over the current wallpaper, showing the new
   image.
2. Once fully opaque, the actual desktop picture is swapped underneath via
   `osascript`/System Events — invisible, since the window still fully
   covers it.
3. The window fades back out, revealing the real (now-updated) desktop.

Concurrent invocations (e.g. rapid re-taps of a menu bar button) are
serialized with a file lock (`/tmp/fade_wallpaper.lock`); a new run will
wait up to 4 seconds for a prior run to finish before giving up quietly.
Logs are written to `/tmp/fade_wallpaper.log`.
