# -*- coding: utf-8 -*-
"""
PV_PL seals - Agisoft Metashape Professional plugins (CPU). Menu "Seals" with four tools:

  0   plugin_build.py  builds a model detailed enough for seals (align, depth maps, mesh, orthomosaic)
  2D  plugin_2d.py  seals on the orthomosaic -> polygon layer "Seals ..." (+ CSV/KML)
  3D  plugin_3d.py  3D measurements of those polygons on the model/DEM, 3D lines and seal bodies,
                    switching the 3D window
  Scale  plugin_scale.py  scale of the orthomosaic checked through rocks against a flight with rods:
                    control points on a page in the browser (scale_page/, served by scale_server.py)

common.py holds the shared helpers, resolution.py the resolution check that Build, 2D and 3D show
before they start. Importing this package inside Metashape adds the menu.
"""
import sys

# menu items of earlier versions of this plugin, removed when the new ones are added
_OLD_MENUS = ("Seals/Detect seals on orthomosaic (CPU)...", "Seals/Measure seals in 3D (CPU)...",
              "Seals/3D view: site model + seal lines", "Seals/3D view: seal bodies only",
              "Seals/Reload plugin code")


def register():
    import Metashape
    from metashape_plugin import plugin_2d, plugin_3d, plugin_build, plugin_scale
    for label in _OLD_MENUS + (plugin_build.MENU, plugin_2d.MENU, plugin_3d.MENU, plugin_scale.MENU):
        try:
            Metashape.app.removeMenuItem(label)
        except Exception:
            pass
    # the dialogs are looked up at click time, so "Reload code" takes effect without re-adding the menu
    Metashape.app.addMenuItem(plugin_build.MENU, lambda: sys.modules["metashape_plugin.plugin_build"].show_dialog())
    Metashape.app.addMenuItem(plugin_2d.MENU, lambda: sys.modules["metashape_plugin.plugin_2d"].show_dialog())
    Metashape.app.addMenuItem(plugin_3d.MENU, lambda: sys.modules["metashape_plugin.plugin_3d"].show_dialog())
    Metashape.app.addMenuItem(plugin_scale.MENU, lambda: sys.modules["metashape_plugin.plugin_scale"].show_dialog())


# loaders written by earlier versions import "metashape_plugin.pv_pl_seals"
sys.modules.setdefault(__name__ + ".pv_pl_seals", sys.modules[__name__])

try:
    import Metashape as _ms  # noqa: F401  (only present inside Metashape)
    _IN_METASHAPE = True
except ImportError:
    _IN_METASHAPE = False

if _IN_METASHAPE:
    try:
        register()
        from metashape_plugin.common import REPO
        print("Seals plugins (PV_PL, CPU): Build, 2D, 3D and Scale loaded from", REPO)
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("Seals plugins failed to load:", e)
