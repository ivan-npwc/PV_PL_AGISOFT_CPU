# -*- coding: utf-8 -*-
"""
Creates a small loader in Metashape's autostart scripts folder that loads the plugin
straight from this repository. The code stays here: after editing files, use
the "Reload code" button in either plugin window (or restart Metashape).

Usage: python install_plugin.py [scripts_folder]
Default folder: %LOCALAPPDATA%\\Agisoft\\Metashape Pro\\scripts
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LOADER = '''# -*- coding: utf-8 -*-
# Loader of the Seals plugins Build, 2D and 3D (PV_PL, CPU). Created by install_plugin.py - delete this file to disable.
import sys
REPO = {repo!r}
if REPO not in sys.path:
    sys.path.insert(0, REPO)
try:
    import metashape_plugin  # noqa: F401  (adds the "Seals" menu: Build, 2D and 3D)
except Exception as e:
    import traceback
    traceback.print_exc()
    print("Seals plugins failed to load:", e)
'''


def main():
    if len(sys.argv) > 1:
        dst = sys.argv[1]
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/share")
        dst = os.path.join(base, "Agisoft", "Metashape Pro", "scripts")
    os.makedirs(dst, exist_ok=True)
    path = os.path.join(dst, "pv_pl_seals_loader.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(LOADER.format(repo=REPO))
    print("Plugin loader:", path)
    print("Plugin code:", REPO)


if __name__ == "__main__":
    main()
