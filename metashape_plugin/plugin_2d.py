# -*- coding: utf-8 -*-
"""
Seals 2D - Agisoft Metashape Professional plugin: seals on the orthomosaic (CPU).

pvpl chain: model 1 (land/water) -> model 2 (seals) -> model 3 (precise contour).
The orthomosaic is read straight from the project: Metashape does not expose its pixels to
Python, so the plugin exports large blocks to a temp folder, reads and deletes them.

Output: polygon layer "Seals ..." (one polygon per seal; attributes conf, length_m, width_m,
area_m2, refined, on_land, at_edge, view_deg, side_view), optional "Land ..." and coarse-contour layers, CSV/KML/JSON next to
the project. The "Seals ..." layer is the input of the 3D plugin (plugin_3d).

Menu: "Seals/2D: Detect seals on orthomosaic (CPU)..."
"""
import csv
import datetime
import json
import math
import os
import shutil
import sys
import tempfile
import time

from metashape_plugin.common import (REPO, Metashape, _is_geographic, _qt, _read_world_file, _transform_poly,
                                     check_deps, dspin,
                                     exec_dialog, load_opts, main_window, make_progress, message, reload_code,
                                     result_box, results_dir, save_opts, show_results, write_text)

MENU = "Seals/2D: Detect seals on orthomosaic (CPU)..."
APP = "SealsCPU"   # QSettings name (kept from earlier versions: remembered dialog values stay)
UI_DEFAULTS = {"models_dir": os.path.join(REPO, "models"), "only_selected": False, "coarse_layer": False,
               "all_blocks": True}


# =====================================================================
#              reading the orthomosaic from the project in blocks
# =====================================================================
class MetashapeOrthoReader(object):
    """read(xmin, ymax, w, h, rx, ry) -> (h, w, 4) uint8 RGBA from the chunk orthomosaic.

    Every exportRaster call makes Metashape flash its own progress window (it cannot be
    hidden from Python), so exports are kept to a minimum:
      * fine requests (seals, contours) are served from large native-resolution tiles
        (tile_px x tile_px), exported once and kept in memory (up to cache_mb);
      * strongly downsampled requests (water model) are exported directly, one per block.
    """

    def __init__(self, chunk, tmpdir, units_per_m=(1.0, 1.0), tile_px=6144, cache_mb=1500):
        import math
        from collections import OrderedDict
        self.chunk, self.ortho, self.tmpdir = chunk, chunk.orthomosaic, tmpdir
        o = self.ortho
        self.rx0, self.ry0 = o.resolution * units_per_m[0], o.resolution * units_per_m[1]
        self.left, self.top = o.left, o.top
        self.W0 = int(math.ceil((o.right - o.left) / self.rx0))
        self.H0 = int(math.ceil((o.top - o.bottom) / self.ry0))
        self.tile = int(tile_px)
        self.cache, self.cache_bytes, self.cache_max = OrderedDict(), 0, cache_mb * 1024 * 1024
        self.n_exports, self.t_export = 0, 0.0

    def _export(self, path, xmin, ymin, xmax, ymax, rx, ry):
        region = Metashape.BBox()
        region.min = Metashape.Vector([xmin, ymin])
        region.max = Metashape.Vector([xmax, ymax])
        kw = dict(path=path, source_data=Metashape.OrthomosaicData, save_world=True, save_alpha=True,
                  white_background=False, region=region, resolution_x=rx, resolution_y=ry)
        fmt = getattr(getattr(Metashape, "ImageFormat", Metashape), "ImageFormatTIFF", None)
        if fmt is not None:
            kw["image_format"] = fmt
        try:
            kw["projection"] = self.ortho.projection
        except Exception:
            pass
        try:
            comp = Metashape.ImageCompression()
            comp.tiff_compression = Metashape.ImageCompression.TiffCompressionNone
            comp.tiff_big = False
            kw["image_compression"] = comp
        except Exception:
            pass
        try:
            self.chunk.exportRaster(**kw)
        except TypeError:
            for k in ("image_compression", "projection"):
                kw.pop(k, None)
            self.chunk.exportRaster(**kw)

    def _export_region(self, xmin, ymax, w, h, rx, ry):
        """One exportRaster call: region at pixel size rx, ry -> (h, w, 4) RGBA."""
        import cv2
        import numpy as np
        w, h = int(w), int(h)
        out = np.zeros((h, w, 4), np.uint8)
        o = self.ortho
        xmax, ymin = xmin + w * rx, ymax - h * ry
        if min(xmax, o.right) <= max(xmin, o.left) or min(ymax, o.top) <= max(ymin, o.bottom):
            return out                                      # empty outside the orthomosaic
        # exportRaster can return a raster one pixel smaller than the region asked for. Two blocks side by
        # side would then have an empty line between them, so a margin of 2 pixels is exported around the
        # block; the block itself is cut out below by the world file.
        m = 2
        cx0, cx1 = max(xmin - m * rx, o.left), min(xmax + m * rx, o.right)
        cy0, cy1 = max(ymin - m * ry, o.bottom), min(ymax + m * ry, o.top)
        self.n_exports += 1
        path = os.path.join(self.tmpdir, "blk_%05d.tif" % self.n_exports)
        t = time.time()
        try:
            self._export(path, cx0, cy0, cx1, cy1, rx, ry)
            img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            wf = _read_world_file(path)
            if img is None or wf is None:
                return out
            if img.dtype != np.uint8:
                img = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
            if img.ndim == 2:
                img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
            alpha = img[:, :, 3] if img.shape[2] == 4 else np.full(img.shape[:2], 255, np.uint8)
            rgba = np.dstack([img[:, :, 2], img[:, :, 1], img[:, :, 0], alpha])
            A, D, B, E, C, F = wf
            if abs(abs(A) - rx) > 0.01 * rx or abs(abs(E) - ry) > 0.01 * ry:  # different pixel size
                sx, sy = abs(A) / rx, abs(E) / ry
                rgba = cv2.resize(rgba, (max(1, int(round(rgba.shape[1] * sx))), max(1, int(round(rgba.shape[0] * sy)))),
                                  interpolation=cv2.INTER_LINEAR)
                A, E = rx, -ry
            X0, Y0 = C - A / 2.0, F - E / 2.0
            u0, v0 = int(round((xmin - X0) / A)), int(round((ymax - Y0) / E))
            sx0, sy0, dx0, dy0 = max(0, u0), max(0, v0), max(0, -u0), max(0, -v0)
            cw, ch = min(rgba.shape[1] - sx0, w - dx0), min(rgba.shape[0] - sy0, h - dy0)
            if cw > 0 and ch > 0:
                out[dy0:dy0 + ch, dx0:dx0 + cw] = rgba[sy0:sy0 + ch, sx0:sx0 + cw]
        except Exception as e:
            print("Seals: block not read (%s)" % e)
        finally:
            self.t_export += time.time() - t
            for f in os.listdir(self.tmpdir):
                try:
                    os.remove(os.path.join(self.tmpdir, f))
                except Exception:
                    pass
        return out

    def _get_tile(self, i, j):
        key = (i, j)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        T = self.tile
        w, h = min(T, self.W0 - i * T), min(T, self.H0 - j * T)
        arr = self._export_region(self.left + i * T * self.rx0, self.top - j * T * self.ry0, w, h, self.rx0, self.ry0)
        self.cache[key] = arr
        self.cache_bytes += arr.nbytes
        while self.cache_bytes > self.cache_max and len(self.cache) > 1:
            _, old = self.cache.popitem(last=False)
            self.cache_bytes -= old.nbytes
        return arr

    def __call__(self, xmin, ymax, w, h, rx, ry):
        import math
        import cv2
        import numpy as np
        w, h = int(w), int(h)
        sx, sy = rx / self.rx0, ry / self.ry0
        if min(sx, sy) >= 2.0:  # strong downsampling (water): direct export at the requested pixel size
            return self._export_region(xmin, ymax, w, h, rx, ry)
        u0, v0 = (xmin - self.left) / self.rx0, (self.top - ymax) / self.ry0   # request corner, native px
        a0, b0 = int(math.floor(u0)) - 1, int(math.floor(v0)) - 1
        a1, b1 = int(math.ceil(u0 + w * sx)) + 1, int(math.ceil(v0 + h * sy)) + 1
        buf = np.zeros((b1 - b0, a1 - a0, 4), np.uint8)
        T = self.tile
        for j in range(max(0, b0 // T), min((self.H0 - 1) // T, (b1 - 1) // T) + 1):
            for i in range(max(0, a0 // T), min((self.W0 - 1) // T, (a1 - 1) // T) + 1):
                t = self._get_tile(i, j)
                tx0, ty0 = i * T, j * T
                xa, xb = max(a0, tx0), min(a1, tx0 + t.shape[1])
                ya, yb = max(b0, ty0), min(b1, ty0 + t.shape[0])
                if xb > xa and yb > ya:
                    buf[ya - b0:yb - b0, xa - a0:xb - a0] = t[ya - ty0:yb - ty0, xa - tx0:xb - tx0]
        M = np.float32([[sx, 0, (u0 - a0) + 0.5 * sx - 0.5], [0, sy, (v0 - b0) + 0.5 * sy - 0.5]])
        return cv2.warpAffine(buf, M, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))


# =====================================================================
#                           run and output
# =====================================================================
def block_label(chunk):
    try:
        from metashape_plugin.plugin_build import BLOCK_KEY, meta_get
        b = meta_get(chunk, BLOCK_KEY)
        return "%s (block %s)" % (chunk.label, b) if b else None
    except Exception:
        return None


def block_core_poly(chunk, crs):
    """Core polygon of a block chunk (built by the Build plugin) in `crs`, or None."""
    try:
        import numpy as np
        from metashape_plugin.plugin_build import block_core
        bc = block_core(chunk)
        if bc is None:
            return None
        wkt, ring = bc
        if crs is None or wkt == crs.wkt:
            pts = ring
        else:
            pts = _transform_poly(ring, Metashape.CoordinateSystem(wkt), crs)
        return np.array(pts, np.float64)
    except Exception as e:
        print("Seals 2D: block core not used (%s)" % e)
        return None


def _selected_polygons(chunk, crs):
    import numpy as np
    polys = []
    if chunk.shapes is None:
        return polys
    src = chunk.shapes.crs
    for sh in chunk.shapes:
        if not getattr(sh, "selected", False):
            continue
        try:
            g = sh.geometry
            if "Polygon" not in str(g.type):
                continue
            pts = []
            for v in g.coordinates[0]:
                v2 = Metashape.Vector([v.x, v.y])
                if src is not None and crs is not None and src.wkt != crs.wkt:
                    v2 = Metashape.CoordinateSystem.transform(v2, src, crs)
                pts.append([v2.x, v2.y])
            if len(pts) >= 3:
                polys.append(np.array(pts, np.float64))
        except Exception:
            continue
    return polys


def run_on_chunk(chunk, params, ui_opts, progress=None, log=print, folder=None):
    """Full run for a chunk + layers and table. Returns the result dict."""
    from pvpl import SealPipeline
    ortho = chunk.orthomosaic
    if ortho is None:
        raise RuntimeError("The active chunk has no orthomosaic.")
    crs = ortho.crs
    pipe = SealPipeline(ui_opts["models_dir"], params, log=log)
    log(pipe.describe())
    if _is_geographic(crs):
        lat = math.radians((ortho.top + ortho.bottom) / 2.0)
        upm = (1.0 / (111320.0 * max(0.05, math.cos(lat))), 1.0 / 110540.0)
    else:
        upm = (1.0, 1.0)
    region = _selected_polygons(chunk, crs) if ui_opts.get("only_selected") else None
    if ui_opts.get("only_selected") and not region:
        raise RuntimeError("No polygons selected.")
    core = block_core_poly(chunk, crs)
    if core is not None and not region:
        region = [core]          # a block of a model project: only seals with the centre in its core
    tmp = tempfile.mkdtemp(prefix="pvpl_")
    try:
        reader = MetashapeOrthoReader(chunk, tmp, upm)
        res = pipe.run(reader, (ortho.left, ortho.top, ortho.right, ortho.bottom), upm, region, progress)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    res["stats"].update(exports=reader.n_exports, t_export_s=round(reader.t_export, 1),
                        ortho_res_mm=round(ortho.resolution * 1000, 2))
    if core is not None:
        from pvpl.geometry import point_in_polys
        keep = [s for s in res["seals"] if point_in_polys(float(s["x"]), float(s["y"]), [core])]
        res["stats"]["block"] = block_label(chunk)
        res["stats"]["outside_block_core"] = len(res["seals"]) - len(keep)
        res["seals"] = keep
    from metashape_plugin import resolution as RES
    res["stats"]["scale"] = RES.scale_check(chunk)
    try:
        angles = RES.view_angles(chunk, [(float(s["x"]), float(s["y"])) for s in res["seals"]], crs)
    except Exception as e:
        log("Seals 2D: angles of view not found: %s" % e)
        angles = [None] * len(res["seals"])
    for s, a in zip(res["seals"], angles):
        s["view_deg"], s["side_view"] = a, a is not None and a > RES.MAX_VIEW_DEG
    res["stats"].update(view_limit_deg=RES.MAX_VIEW_DEG, side_view=sum(1 for s in res["seals"] if s["side_view"]))
    _write_results(chunk, crs, res, params, ui_opts, folder)
    res["crs"] = crs
    return res


def run_blocks(blocks, params, ui_opts, progress=None, log=print):
    """2D detection in every block chunk of a model project (Build plugin) one after another.
    Each block keeps only the seals with the centre in its core, so together every seal is found
    once. Each block gets its own "Seals ..." layer and folder; the top folder gets the combined
    seals_all_blocks.csv / .kml. Returns {"blocks": [(chunk, res)], "folder", "csv", "kml", "n"}."""
    stamp = datetime.datetime.now()
    top = results_dir("2D", stamp)
    out = []
    for k, blk in enumerate(blocks):
        def prog(stage, done, total, n, k=k, blk=blk):
            return progress is None or progress(stage, done, total, n, k, len(blocks), blk.label)
        res = run_on_chunk(blk, params, ui_opts, prog, log, folder=os.path.join(top, blk.label))
        out.append((blk, res))
    allseals, names, crs = [], [], None
    rows = []
    for blk, res in out:
        crs = crs or res.get("crs")
        tag = blk.label.split("_")[0]
        for n, sl in enumerate(res["seals"], 1):
            allseals.append(sl)
            names.append("%s_seal_%d" % (tag, n))
            rows.append([blk.label, n, "%s_seal_%d" % (tag, n), "%.6f" % sl["x"], "%.6f" % sl["y"], "%.3f" % sl["conf"],
                         "%.3f" % sl["length_m"], "%.3f" % sl["width_m"], "%.4f" % sl["area_m2"],
                         int(sl["refined"]), int(sl["on_land"]), int(sl["at_edge"]), _deg(sl), int(sl["side_view"])])
    csv_path = os.path.join(top, "seals_all_blocks.csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(["block", "id", "label", "x", "y", "conf", "length_m", "width_m", "area_m2", "refined", "on_land",
                     "at_edge", "view_deg", "side_view"])
        wr.writerows(rows)
    kml = os.path.join(top, "seals_all_blocks.kml")
    ok = _write_kml(kml, {"seals": allseals, "land_polys": []}, crs, "Seals, all blocks", names) if crs else False
    with open(os.path.join(top, "run.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "Seals 2D (all blocks)", "time": stamp.isoformat(timespec="seconds"),
                   "project": Metashape.app.document.path or "", "params": params,
                   "blocks": [{"chunk": b.label, "layer": r.get("layer"), "seals": len(r["seals"]),
                               "folder": os.path.basename(r["folder"]), "stats": r["stats"]} for b, r in out]},
                  f, ensure_ascii=False, indent=1, default=str)
    return {"blocks": out, "folder": top, "csv": csv_path, "kml": kml if ok else None, "n": len(allseals)}


def _deg(s):
    """The angle of view of a seal for the attributes and tables ("" if unknown)."""
    return "%.1f" % s["view_deg"] if s.get("view_deg") is not None else ""


def _side_line(n, limit):
    """Seals seen only from the side, in words, for the result window and summary.txt ("" if there are none)."""
    if not n:
        return ""
    return ("Seen only from the side (side_view = 1): %d. No photo saw them within %g degrees of the vertical: count "
            "them, but do not use their lengths.\n" % (n, limit))


def _to_shape_crs(pts, crs, shapes):
    if shapes.crs is None or shapes.crs.wkt == crs.wkt:
        return [[float(x), float(y)] for x, y in pts]
    out = []
    for x, y in pts:
        v = Metashape.CoordinateSystem.transform(Metashape.Vector([float(x), float(y)]), crs, shapes.crs)
        out.append([v.x, v.y])
    return out


def _add_polygon(shapes, grp, label, pts, crs, attrs=None):
    pts = _to_shape_crs(pts, crs, shapes)
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    sh = shapes.addShape()
    sh.group = grp
    sh.label = label
    sh.geometry = Metashape.Geometry.Polygon(pts)
    for k, v in (attrs or {}).items():
        try:
            sh.attributes[k] = v
        except Exception:
            pass
    return sh


def _to_wgs84(pts, crs):
    """CRS coordinates -> (lon, lat) for KML."""
    try:
        if crs is not None and crs.name.strip().upper() in ("WGS 84", "WGS84") and _is_geographic(crs):
            return [(float(x), float(y)) for x, y in pts]
        wgs = Metashape.CoordinateSystem("EPSG::4326")
        out = []
        for x, y in pts:
            v = Metashape.CoordinateSystem.transform(Metashape.Vector([float(x), float(y), 0.0]), crs, wgs)
            out.append((v.x, v.y))
        return out
    except Exception:
        return None


def _write_kml(path, res, crs, title, names=None):
    """Seal polygons (+ land) as KML: File > Import > Import Shapes in Metashape, or Google Earth."""
    from xml.sax.saxutils import escape

    def ring(pts):
        ll = _to_wgs84(pts, crs)
        if ll is None:
            return None
        if ll[0] != ll[-1]:
            ll.append(ll[0])
        return " ".join("%.9f,%.9f,0" % p for p in ll)

    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           "<name>%s</name>" % escape(title),
           '<Style id="seal"><LineStyle><color>ffff00ff</color><width>2</width></LineStyle>'
           '<PolyStyle><fill>0</fill></PolyStyle></Style>',
           '<Style id="land"><LineStyle><color>ffffa000</color><width>1</width></LineStyle>'
           '<PolyStyle><fill>0</fill></PolyStyle></Style>', "<Folder><name>Seals</name>"]
    for n, s in enumerate(res["seals"], 1):
        r = ring(s["world"])
        if r is None:
            return False
        data = "".join('<Data name="%s"><value>%s</value></Data>' % (k, v) for k, v in (
            ("conf", "%.3f" % s["conf"]), ("length_m", "%.3f" % s["length_m"]), ("width_m", "%.3f" % s["width_m"]),
            ("area_m2", "%.4f" % s["area_m2"]), ("refined", int(s["refined"])), ("on_land", int(s["on_land"])),
            ("at_edge", int(s["at_edge"])), ("view_deg", _deg(s)), ("side_view", int(s["side_view"]))))
        out.append("<Placemark><name>%s</name><styleUrl>#seal</styleUrl><ExtendedData>%s</ExtendedData>"
                   "<Polygon><outerBoundaryIs><LinearRing><coordinates>%s</coordinates></LinearRing></outerBoundaryIs>"
                   "</Polygon></Placemark>" % (names[n - 1] if names else "seal_%d" % n, data, r))
    out.append("</Folder>")
    if res.get("land_polys"):
        out.append("<Folder><name>Land</name><visibility>0</visibility>")
        for n, p in enumerate(res["land_polys"], 1):
            r = ring(p)
            if r:
                out.append("<Placemark><name>land_%d</name><visibility>0</visibility><styleUrl>#land</styleUrl>"
                           "<Polygon><outerBoundaryIs><LinearRing><coordinates>%s</coordinates></LinearRing>"
                           "</outerBoundaryIs></Polygon></Placemark>" % (n, r))
        out.append("</Folder>")
    out.append("</Document></kml>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return True


def _write_results(chunk, crs, res, params, ui_opts, folder=None):
    if chunk.shapes is None:
        chunk.shapes = Metashape.Shapes()
        chunk.shapes.crs = chunk.crs if chunk.crs is not None else crs
    shapes = chunk.shapes
    stamp = datetime.datetime.now()
    seals = res["seals"]
    if ui_opts.get("land_layer", True) and res["land_polys"]:
        g = shapes.addGroup(); g.label = "Land %s" % stamp.strftime("%Y-%m-%d %H:%M")
        for n, p in enumerate(res["land_polys"], 1):
            _add_polygon(shapes, g, "land_%d" % n, p, crs)
        res["land_layer"] = g.label
    if ui_opts.get("coarse_layer"):
        g = shapes.addGroup(); g.label = "Seals coarse contours %s" % stamp.strftime("%Y-%m-%d %H:%M")
        for n, s in enumerate(seals, 1):
            _add_polygon(shapes, g, "seal_%d_coarse" % n, s["coarse_world"], crs, {"conf": "%.3f" % s["conf"]})
    g = shapes.addGroup(); g.label = "Seals %s (n=%d)" % (stamp.strftime("%Y-%m-%d %H:%M"), len(seals))
    for n, s in enumerate(seals, 1):
        _add_polygon(shapes, g, "seal_%d" % n, s["world"], crs, {
            "conf": "%.3f" % s["conf"], "length_m": "%.3f" % s["length_m"], "width_m": "%.3f" % s["width_m"],
            "area_m2": "%.4f" % s["area_m2"], "refined": "%d" % s["refined"], "on_land": "%d" % s["on_land"],
            "at_edge": "%d" % s["at_edge"], "view_deg": _deg(s), "side_view": "%d" % s["side_view"]})
    res["layer"] = g.label
    # all files of this run in its own folder: <project>_seals/2D_<time>/
    if folder:
        os.makedirs(folder, exist_ok=True)
    else:
        folder = results_dir("2D", stamp)
    res["folder"] = folder
    res["csv"] = os.path.join(folder, "seals.csv")
    with open(res["csv"], "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(["id", "x", "y", "conf", "length_m", "width_m", "area_m2", "refined", "on_land", "at_edge",
                     "view_deg", "side_view"])
        for n, s in enumerate(seals, 1):
            wr.writerow([n, "%.6f" % s["x"], "%.6f" % s["y"], "%.3f" % s["conf"], "%.3f" % s["length_m"],
                         "%.3f" % s["width_m"], "%.4f" % s["area_m2"], int(s["refined"]), int(s["on_land"]),
                         int(s["at_edge"]), _deg(s), int(s["side_view"])])
    kml = os.path.join(folder, "seals.kml")
    res["kml"] = kml if _write_kml(kml, res, crs, res["layer"]) else None
    files = sorted(set(os.listdir(folder)) | {"run.json", "summary.txt"})
    with open(os.path.join(folder, "run.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "Seals 2D", "time": stamp.isoformat(timespec="seconds"),
                   "project": Metashape.app.document.path or "", "chunk": chunk.label,
                   "crs": crs.name if crs is not None else None, "layer": res["layer"],
                   "land_layer": res.get("land_layer"), "params": params, "models": res["describe"],
                   "stats": res["stats"], "files": files},
                  f, ensure_ascii=False, indent=1, default=str)


# =====================================================================
#                              dialog
# =====================================================================
def confirm_resolution(chunk, seal_len, title, go, need2d=True, surface=None):
    """Resolution check before a 2D/3D run: True to go on. If the project is not detailed enough
    for seals (2D orthomosaic or the 3D surface), asks: build the model / go anyway / close."""
    from metashape_plugin import resolution as RES
    rep = RES.check(chunk, seal_len, surface=surface, need2d=need2d)
    bad = [k for k, lv in (("2D detection", rep.level2d if need2d else "good"),
                           ("3D measurements", rep.level3d)) if lv in ("insufficient", "missing")]
    print(rep.text())
    if not bad:
        return True
    txt = ("The project is not detailed enough for %s of seals:\n\n%s\n\n"
           "\"Seals/0: Build 3D model for seal measurements\" builds what is missing "
           "(depth maps, mesh, orthomosaic) and checks the result." % (" and ".join(bad), rep.text()))
    choice = result_box(title, txt, ["Build 3D model...", go])
    if choice == "Build 3D model...":
        from metashape_plugin import plugin_build
        plugin_build.show_dialog()
        return False
    return choice == go


def confirm_blocks(blocks, seal_len, title, go, need2d=True, surface_of=None):
    """Resolution check of all blocks before a run: True to go on."""
    from metashape_plugin import resolution as RES
    _, text, bad = RES.check_blocks(blocks, seal_len, need2d=need2d, surface_of=surface_of)
    print(text)
    if not bad:
        return True
    txt = ("Not detailed enough in %d of %d blocks:\n%s\n\n%s" % (
        len(set(b for b, _ in bad)), len(blocks), ", ".join("%s (%s)" % x for x in bad), text))
    choice = result_box(title, txt, ["Build 3D model...", go])
    if choice == "Build 3D model...":
        from metashape_plugin import plugin_build
        plugin_build.show_dialog()
        return False
    return choice == go


def show_dialog():
    QtCore, QtWidgets = _qt()
    title = "Seals 2D"
    if not check_deps(title):
        return
    from pvpl import DEFAULTS
    parent = main_window()
    chunk = Metashape.app.document.chunk
    from metashape_plugin.plugin_build import block_chunks
    blocks = [b for b in block_chunks(Metashape.app.document) if getattr(b, "orthomosaic", None) is not None]
    if (chunk is None or chunk.orthomosaic is None) and not blocks:
        if result_box(title, "The active chunk has no orthomosaic.\n\n\"Seals/0: Build 3D model for seal "
                             "measurements\" builds the depth maps, mesh and orthomosaic.",
                      ["Build 3D model..."]) == "Build 3D model...":
            from metashape_plugin import plugin_build
            plugin_build.show_dialog()
        return
    info = chunk if chunk is not None and chunk.orthomosaic is not None else blocks[0]   # for the labels
    o = load_opts(APP, dict(DEFAULTS, **UI_DEFAULTS))
    if not os.path.isdir(o["models_dir"]):
        o["models_dir"] = UI_DEFAULTS["models_dir"]
    action = {"do": None}

    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("Seals 2D: detect seals on orthomosaic (CPU)")
    dlg.setMinimumWidth(600)
    top = QtWidgets.QVBoxLayout(dlg)
    from metashape_plugin import resolution as RES
    g_res = QtWidgets.QGroupBox("Project resolution (2D detection and later 3D measurements)")
    v_res = QtWidgets.QVBoxLayout(g_res)
    lb_res = QtWidgets.QLabel(); lb_res.setWordWrap(True); lb_res.setTextFormat(QtCore.Qt.RichText)
    v_res.addWidget(lb_res)
    top.addWidget(g_res)
    form = QtWidgets.QFormLayout()
    top.addLayout(form)
    ed_dir = QtWidgets.QLineEdit(o["models_dir"]); bt_dir = QtWidgets.QPushButton("…")
    row = QtWidgets.QHBoxLayout(); row.addWidget(ed_dir); row.addWidget(bt_dir)
    form.addRow("Models folder:", row)
    sp_len = dspin(0.3, 5.0, 0.05, 2, o["seal_len_m"])
    form.addRow("Typical seal length (as annotated), m:", sp_len)
    sp_conf = dspin(0.05, 0.95, 0.05, 2, o["conf"])
    form.addRow("Confidence threshold:", sp_conf)
    cb_water = QtWidgets.QCheckBox("Model 1: search on land only"); cb_water.setChecked(o["use_water"])
    form.addRow(cb_water)
    sp_wres = dspin(1, 100, 1, 0, o["water_res_m"] * 100)
    form.addRow("   water model resolution, cm/px:", sp_wres)
    sp_buf = dspin(0, 10, 0.5, 1, o["land_buffer_m"])
    form.addRow("   buffer around land, m:", sp_buf)
    cb_drop = QtWidgets.QCheckBox("   remove seals in water (otherwise only flag on_land=0)")
    cb_drop.setChecked(o["drop_in_water"])
    form.addRow(cb_drop)
    cb_land = QtWidgets.QCheckBox("   add \"Land\" layer (to check model 1)"); cb_land.setChecked(o["land_layer"])
    form.addRow(cb_land)
    cb_edge = QtWidgets.QCheckBox("remove contours cut by the image edge (otherwise only flag at_edge=1)")
    cb_edge.setChecked(o["drop_at_edge"])
    cb_edge.setToolTip("A contour that touches the edge of the orthomosaic, or a hole in it, is a piece of an object:\n"
                       "often not a whole seal, and it cannot be measured.")
    form.addRow(cb_edge)
    cb_ref = QtWidgets.QCheckBox("Model 3: refine contours"); cb_ref.setChecked(o["use_refine"])
    form.addRow(cb_ref)
    cb_coarse = QtWidgets.QCheckBox("   add coarse contours layer (model 2)"); cb_coarse.setChecked(o["coarse_layer"])
    form.addRow(cb_coarse)
    sp_thr = QtWidgets.QSpinBox(); sp_thr.setRange(0, 256); sp_thr.setValue(o["threads"])
    sp_thr.setSpecialValueText("all cores")
    form.addRow("CPU threads:", sp_thr)
    cb_blocks = QtWidgets.QCheckBox("all %d blocks of the model project (%s ... %s), one after another"
                                    % (len(blocks), blocks[0].label[:2], blocks[-1].label[:2]) if blocks else "")
    cb_blocks.setChecked(bool(blocks) and (o["all_blocks"] or chunk is None or chunk.orthomosaic is None))
    cb_blocks.setEnabled(bool(blocks) and chunk is not None and chunk.orthomosaic is not None)
    cb_blocks.setToolTip("Each block keeps only the seals with the centre in its core, so over all blocks every seal\n"
                         "is found once; every block gets its own \"Seals ...\" layer, and seals_all_blocks.csv /\n"
                         "seals_all_blocks.kml combine them.")
    cb_blocks.setVisible(bool(blocks))
    form.insertRow(0, cb_blocks)
    cb_sel = QtWidgets.QCheckBox("only inside selected polygons"); cb_sel.setChecked(o["only_selected"])
    form.addRow(cb_sel)
    lb = QtWidgets.QLabel(); lb.setWordWrap(True)
    lb.setMinimumHeight(lb.fontMetrics().lineSpacing() * 3 + 6)
    form.addRow(lb)
    bottom = QtWidgets.QHBoxLayout()
    bt_reload = QtWidgets.QPushButton("Reload code")
    bt_reload.setToolTip("Re-read the plugin files after an update, without restarting Metashape")
    bt_run = QtWidgets.QPushButton("Detect")
    bt_run.setDefault(True)
    bt_close = QtWidgets.QPushButton("Close")
    bottom.addWidget(bt_reload); bottom.addStretch(1); bottom.addWidget(bt_run); bottom.addWidget(bt_close)
    top.addLayout(bottom)

    def refresh(*_):
        try:
            if blocks and cb_blocks.isChecked():
                lb_res.setText(RES.check_blocks(blocks, sp_len.value())[0])
            else:
                lb_res.setText(RES.check(info, sp_len.value()).html())
        except Exception as e:
            lb_res.setText("Resolution check failed: %s" % e)
        try:
            from pvpl.models import load_meta
            m = load_meta(os.path.join(ed_dir.text(), "seal_seg.onnx"))
            r_tile = sp_len.value() / float(m.get("seal_len_px_train_tile_median", 501))
            r_seal = r_tile * float(m.get("train_tile_px", 1024)) / float(m.get("train_imgsz", 640))
            ores = RES.raster_res_m(info.orthomosaic)    # metres also for a geographic orthomosaic
            names = [f for f in ("water_land.onnx", "seal_seg.onnx", "seal_refine.onnx")
                     if os.path.exists(os.path.join(ed_dir.text(), f))]
            blk = None if (blocks and cb_blocks.isChecked()) else block_label(info)
            lb.setText("Orthomosaic %.1f mm/px. Seals detected at %.1f mm/px (x%.2f), contours at %.1f mm/px.\n"
                       "Models in folder: %s%s%s" % (ores * 1000, r_seal * 1000, ores / r_seal, r_tile * 1000,
                                                    ", ".join(names) or "none",
                                                    " (draft)" if m.get("draft") else "",
                                                    "\n%s: only seals with the centre in this block's core are kept "
                                                    "(the overlap is counted in the neighbouring block)." % blk
                                                    if blk else ""))
        except Exception as e:
            lb.setText(str(e))

    def browse():
        d = QtWidgets.QFileDialog.getExistingDirectory(dlg, "Models folder", ed_dir.text())
        if d:
            ed_dir.setText(d); refresh()

    def close_with(what):
        action["do"] = what
        dlg.accept() if what == "detect" else dlg.reject()
    bt_dir.clicked.connect(browse); sp_len.valueChanged.connect(refresh)
    cb_blocks.toggled.connect(refresh)
    bt_reload.clicked.connect(lambda: close_with("reload"))
    bt_run.clicked.connect(lambda: close_with("detect"))
    bt_close.clicked.connect(dlg.reject)
    refresh()
    exec_dialog(dlg)
    if action["do"] == "reload":
        reload_code()
        sys.modules[__name__].show_dialog()
        return
    if action["do"] != "detect":
        return
    o.update(models_dir=ed_dir.text(), seal_len_m=sp_len.value(), conf=sp_conf.value(),
             use_water=cb_water.isChecked(), water_res_m=sp_wres.value() / 100.0, land_buffer_m=sp_buf.value(),
             drop_in_water=cb_drop.isChecked(), drop_at_edge=cb_edge.isChecked(),
             land_layer=cb_land.isChecked(), use_refine=cb_ref.isChecked(),
             coarse_layer=cb_coarse.isChecked(), threads=sp_thr.value(), only_selected=cb_sel.isChecked(),
             all_blocks=cb_blocks.isChecked() if blocks else o["all_blocks"])
    use_blocks = bool(blocks) and cb_blocks.isChecked()
    save_opts(APP, o)
    if use_blocks:
        if not confirm_blocks(blocks, o["seal_len_m"], title, "Detect anyway"):
            return
    elif not confirm_resolution(chunk, o["seal_len_m"], title, "Detect anyway"):
        return
    params = {k: o[k] for k in DEFAULTS}
    ui_opts = {k: o[k] for k in o if k not in DEFAULTS}
    ui_opts["land_layer"] = o["land_layer"]

    prog = make_progress(parent, title)
    prog.show()
    QtWidgets.QApplication.processEvents()
    t0 = time.time()
    names = {"water": "Model 1: land/water", "seals": "Models 2-3: seals and contours"}

    def progress(stage, done, total, n, k=0, nb=1, blabel=""):
        frac = done / float(max(1, total))
        val = (k + (0.15 * frac if stage == "water" else 0.15 + 0.85 * frac)) / float(nb)
        prog.setValue(int(val * 1000))
        el = time.time() - t0
        eta = el / val - el if val > 0.02 else 0
        prog.setLabelText("%s%s\nWindows: %d of %d. Seals found: %d.\nElapsed %d min, remaining ~%d min."
                          % ("Block %d of %d (%s). " % (k + 1, nb, blabel) if nb > 1 or blabel else "",
                             names.get(stage, stage), done, total, n, el / 60, eta / 60))
        QtWidgets.QApplication.processEvents()
        return not prog.wasCanceled()

    if use_blocks:
        try:
            allres = run_blocks(blocks, params, ui_opts, progress)
        except Exception as e:
            prog.finish()
            import traceback
            traceback.print_exc()
            from pvpl.pipeline import Cancelled
            message(title, "Stopped." if isinstance(e, Cancelled) else "Error: %s" % e, warning=True)
            return
        prog.finish()
        per = "\n".join("  %s: %d seals (layer \"%s\")" % (b.label, len(r["seals"]), r["layer"])
                         for b, r in allres["blocks"])
        side = _side_line(sum(r["stats"].get("side_view", 0) for _, r in allres["blocks"]), RES.MAX_VIEW_DEG)
        tt = sum(r["stats"].get("t_total_s", 0) for _, r in allres["blocks"])
        scale = RES.scale_line(RES.pick_scale(r["stats"].get("scale") for _, r in allres["blocks"]))
        msg = ("Seals: %d in %d blocks - each seal once, in the block whose core holds its centre\n%s\n%s\n"
               "Results folder:\n%s\n  seals_all_blocks.csv / .kml - all blocks together\n"
               "  <block>\\seals.csv, seals.kml - each block\n\nTime: %.1f min"
               % (allres["n"], len(allres["blocks"]), per, side + (scale + "\n" if scale else ""), allres["folder"], tt / 60.0))
        print(msg)
        write_text(os.path.join(allres["folder"], "summary.txt"), msg)
        actions = ["Measure these seals in 3D..."] if allres["n"] else []
        if show_results(title, msg, allres["folder"], actions) == "Measure these seals in 3D...":
            from metashape_plugin import plugin_3d
            plugin_3d.show_dialog()
        return

    try:
        res = run_on_chunk(chunk, params, ui_opts, progress)
    except Exception as e:
        prog.finish()
        import traceback
        traceback.print_exc()
        from pvpl.pipeline import Cancelled
        message(title, "Stopped." if isinstance(e, Cancelled) else "Error: %s" % e, warning=True)
        return
    prog.finish()
    st = res["stats"]
    if st.get("block"):
        res["layer"] = "%s\n%s: only seals with the centre in this block's core are kept (the others are " \
                       "counted in the neighbouring blocks)" % (res["layer"], st["block"])
    scale = RES.scale_line(st.get("scale"))
    msg = ("Seals: %d (refined %d, removed in water %d, removed at the image edge %d)\nLayer: %s\n%s\n"
           "Results folder:\n%s\n  seals.csv - table, seals.kml - polygons (WGS 84), run.json - parameters\n\n"
           "Time: %.1f min (windows %d of %d, blocks %d, orthomosaic reading %.1f min)\nWater: %s"
           % (len(res["seals"]), st.get("refined", 0), st.get("dropped_in_water", 0), st.get("dropped_at_edge", 0),
              res["layer"], _side_line(st.get("side_view", 0), RES.MAX_VIEW_DEG) + (scale + "\n" if scale else ""),
              res["folder"],
              st["t_total_s"] / 60, st.get("windows_run", 0), st.get("windows_total", 0), st.get("blocks_read", 0),
              st.get("t_export_s", 0) / 60, st.get("water", "-")))
    print(msg)
    write_text(os.path.join(res["folder"], "summary.txt"), msg)
    actions = ["Measure these seals in 3D..."] if res["seals"] else []
    if show_results(title, msg, res["folder"], actions) == "Measure these seals in 3D...":
        from metashape_plugin import plugin_3d
        plugin_3d.show_dialog()
