Fades the desktop wallpaper to a new image on macOS.
Meant to be called from an Apple Shortcuts "Run Shell Script" action:

    /usr/bin/python3 /path/to/fade_wallpaper.py "/path/to/new_image.jpg" 0.6

Argument 1: absolute path to the new wallpaper image
Argument 2 (optional): fade duration in seconds (default 0.6)

Requires: pyobjc-framework-Cocoa, pyobjc-framework-Quartz
Install with:
    pip3 install pyobjc-framework-Cocoa pyobjc-framework-Quartz --break-system-packages
