# -*- coding: utf-8 -*-
"""
Seals 3D - Agisoft Metashape Professional plugin: 3D measurements and 3D shapes of seals (CPU).

Input:  a layer of seal polygons (2D masks, normally the "Seals ..." layer of the 2D plugin)
        + the 3D surface of the same chunk: a model (mesh, preferred) or a DEM.
Output: per seal - lengths (2D, along the body, 3D along the back), widths, heights above the
        ground, cross-section profiles, volume, girth, dorsal surface, mass estimate, ground
        quality: attributes on the polygons, CSV tables, JSON and QA pictures next to the project;
        for viewing in 3D: layers of 3D lines (outline, back line, cross-sections, Hmax pin) and a
        new model "Seals 3D bodies ..." (closed body of every seal between the surface and the
        ground plane, coloured by height) + its PLY file.
The dialog also switches the 3D window between the site model with the lines and the bodies.

How the surface is read without manual export:
  * model - exported once into a temp folder as PLY in a metric CRS (UTM zone for geographic
    projects) with a shift, read, cropped to the seals and deleted;
  * DEM   - exported in a few blocks around the seals (GeoTIFF), read and deleted.
Each export shows Metashape's own short progress window (cannot be hidden from Python).

Menu: "Seals/3D: Measure seals, 3D lines and bodies (CPU)..."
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

from metashape_plugin.common import (Cancelled, Metashape, _affine3d, _call_kw, _crs_kind, _enum, _group_key, _qt,
                                     _read_world_file, _shape_polygon, _transform_poly, _transform_xy, _write_png,
                                     check_deps, dspin, exec_dialog, load_opts, main_window, make_progress, message,
                                     reload_code, results_dir, save_opts, show_results, write_text)

MENU = "Seals/3D: Measure seals, 3D lines and bodies (CPU)..."
APP = "Seals3D"
BODIES_PREFIX = "Seals 3D bodies"
UI_DEFAULTS = {"only_selected": False, "write_attrs": True, "lines3d": True, "bodies": True, "body_step_cm": 2.0,
               "qa_png": True,
               "last_layer": "", "last_source": "", "all_blocks": True}


# =====================================================================
#                       layers, surfaces, CRS
# =====================================================================
def seal_layers(chunk):
    """[(group or None, label, n_polygons)] for groups that contain polygons; newest first."""
    if chunk.shapes is None:
        return []
    cnt, grp = {}, {}
    for sh in chunk.shapes:
        if _shape_polygon(sh) is None:
            continue
        k = _group_key(sh.group)
        cnt[k] = cnt.get(k, 0) + 1
        grp[k] = sh.group
    out = []
    for k, n in cnt.items():
        g = grp[k]
        out.append((g, g.label if g is not None else "(no layer)", n))
    out.sort(key=lambda t: -getattr(t[0], "key", -1) if t[0] is not None else 1)
    return out


def default_layer_index(layers, last=""):
    for i, (_, label, _) in enumerate(layers):
        if last and label == last:
            return i
    for i, (_, label, _) in enumerate(layers):
        if label.startswith("Seals") and "coarse" not in label.lower() and "3D" not in label:
            return i
    return 0


def surface_sources(chunk):
    """[(kind, object, label)]: models first (active one first), then DEMs."""
    out = []
    models = list(getattr(chunk, "models", None) or [])
    if not models and getattr(chunk, "model", None) is not None:
        models = [chunk.model]
    act = getattr(chunk.model, "key", None) if getattr(chunk, "model", None) is not None else None
    models.sort(key=lambda m: 0 if getattr(m, "key", None) == act else 1)
    for m in models:
        lab = m.label or "model %s" % getattr(m, "key", "")
        if getattr(m, "key", None) == act:
            lab += " - active"
        out.append(("model", m, "Model: " + lab))
    dems = list(getattr(chunk, "elevations", None) or [])
    if not dems and getattr(chunk, "elevation", None) is not None:
        dems = [chunk.elevation]
    for d in dems:
        lab = d.label or "DEM %s" % getattr(d, "key", "")
        try:
            lab += " (%.1f cm/px)" % (_dem_res_m(d) * 100)
        except Exception:
            pass
        out.append(("dem", d, "DEM: " + lab))
    return out


def _dem_res_m(dem):
    from metashape_plugin.resolution import raster_res_m
    return raster_res_m(dem)


def _work_crs(chunk, shapes_crs, polys_src):
    """Metric CRS for measuring: projected CRS of the shapes/chunk, else the UTM zone."""
    for c in (shapes_crs, chunk.crs):
        if _crs_kind(c) == "projected":
            return c
    geo = shapes_crs if _crs_kind(shapes_crs) == "geographic" else (chunk.crs if _crs_kind(chunk.crs) == "geographic" else None)
    if geo is not None:
        cx = sum(sum(x for x, _ in p) / len(p) for p in polys_src) / len(polys_src)
        cy = sum(sum(y for _, y in p) / len(p) for p in polys_src) / len(polys_src)
        lon, lat = _transform_xy([(cx, cy)], shapes_crs, geo)[0]
        zone = int((lon + 180.0) // 6.0) % 60 + 1
        return Metashape.CoordinateSystem("EPSG::%d" % ((32600 if lat >= 0 else 32700) + zone))
    return shapes_crs if shapes_crs is not None else chunk.crs


# =====================================================================
#                              surfaces
# =====================================================================
def load_model_surface(chunk, model, crs, shift, seal_boxes, tmpdir, margin, log=print):
    """Export the model as PLY in `crs` with `shift`, read it in local coordinates, crop to seals."""
    import numpy as np
    from pvpl import morpho3d as m3
    path = os.path.join(tmpdir, "model.ply")
    prev = getattr(chunk, "model", None)
    switch = model is not None and (prev is None or getattr(prev, "key", None) != getattr(model, "key", None))
    t = time.time()
    try:
        if switch:
            chunk.model = model
        kw = dict(path=path, binary=True, precision=6, save_texture=False, save_uv=False, save_normals=False,
                  save_colors=False, save_confidence=False, save_cameras=False, save_markers=False,
                  save_comment=False, save_metadata_xml=False, embed_texture=False, clip_to_boundary=False,
                  format=_enum("ModelFormat", "ModelFormatPLY"), crs=crs,
                  shift=Metashape.Vector([shift[0], shift[1], 0.0]))
        if kw["format"] is None:
            kw.pop("format")
        _call_kw(chunk.exportModel, kw, log=log)
    finally:
        if switch and prev is not None:
            chunk.model = prev
    t_exp = time.time() - t
    V, F = m3.read_ply(path)
    try:
        os.remove(path)
    except Exception:
        pass
    # did Metashape subtract the shift, add it, or ignore it? compare with where the seals are
    b = np.asarray(seal_boxes, np.float64)
    c = np.array([(b[:, 0].mean() + b[:, 2].mean()) / 2.0, (b[:, 1].mean() + b[:, 3].mean()) / 2.0])
    med = np.median(V[::max(1, len(V) // 200000), :2], axis=0)
    sh = np.array(shift[:2], np.float64)
    best = None
    for name, off in (("subtracted", 0.0 * sh), ("not applied", sh), ("added", 2.0 * sh)):
        d = float(np.hypot(*(med - off - c)))
        if best is None or d < best[0]:
            best = (d, name, off)
    if best[0] > 20000:
        raise RuntimeError("Model coordinates do not match the seal polygons (model centre %.0f m away). "
                           "Check that the layer and the model belong to this chunk." % best[0])
    if best[1] != "subtracted":
        V[:, :2] -= best[2]
        log("Seals 3D: export shift was %s by Metashape - corrected." % best[1])
        if getattr(m3.read_ply, "vertex_dtype", "") in ("float32", "<f4"):
            log("Seals 3D: WARNING - model coordinates were written as float32 without shift: "
                "precision is only a few cm.")
    n0, nv0 = len(F), len(V)
    F = m3.crop_mesh(V, F, seal_boxes, margin=margin)
    used = np.unique(F)                       # keep only the vertices of the cropped part
    V = V[used]
    F = np.searchsorted(used, F).astype(np.int32)
    surf = m3.MeshSurface(V, F)
    info = {"source": "model", "faces_total": int(n0), "faces_used": int(len(F)), "vertices": int(nv0),
            "t_export_s": round(t_exp, 1), "t_load_s": round(time.time() - t - t_exp, 1), "shift": best[1]}
    return surf, info


class DemSurface(object):
    """Height grid from the chunk DEM: exported in blocks (block_px at the DEM resolution) on demand."""

    def __init__(self, chunk, dem, crs, shift, tmpdir, block_px=4096, log=print):
        self.chunk, self.dem, self.crs, self.shift, self.tmp = chunk, dem, crs, shift, tmpdir
        self.res = max(_dem_res_m(dem), 0.005)
        self.S = block_px * self.res
        self.blocks, self.n_exports, self.t_export, self.log = {}, 0, 0.0, log

    def _export(self, i, j):
        import cv2
        import numpy as np
        pad = 4 * self.res
        x0, y0 = i * self.S - pad, j * self.S - pad
        x1, y1 = (i + 1) * self.S + pad, (j + 1) * self.S + pad
        region = Metashape.BBox()
        region.min = Metashape.Vector([x0 + self.shift[0], y0 + self.shift[1]])
        region.max = Metashape.Vector([x1 + self.shift[0], y1 + self.shift[1]])
        self.n_exports += 1
        path = os.path.join(self.tmp, "dem_%04d.tif" % self.n_exports)
        prev = getattr(self.chunk, "elevation", None)
        switch = prev is None or getattr(prev, "key", None) != getattr(self.dem, "key", None)
        t = time.time()
        try:
            if switch:
                self.chunk.elevation = self.dem
            kw = dict(path=path, source_data=_enum("DataSource", "ElevationData"), region=region,
                      resolution_x=self.res, resolution_y=self.res, save_world=True, nodata_value=-32767,
                      image_format=_enum("ImageFormat", "ImageFormatTIFF"))
            proj = None
            try:
                proj = Metashape.OrthoProjection()
                proj.crs = self.crs
            except Exception:
                proj = None
            for pv in ([proj] if proj is not None else []) + [self.crs]:
                try:
                    _call_kw(self.chunk.exportRaster, dict(kw, projection=pv),
                             required=("path", "region", "projection", "source_data"), log=self.log)
                    break
                except (TypeError, ValueError):
                    continue
            img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            wf = _read_world_file(path)
        except Exception as e:
            self.log("Seals 3D: DEM block not read (%s)" % e)
            img, wf = None, None
        finally:
            if switch and prev is not None:
                self.chunk.elevation = prev
            self.t_export += time.time() - t
            for f in os.listdir(self.tmp):
                if f.startswith("dem_"):
                    try:
                        os.remove(os.path.join(self.tmp, f))
                    except Exception:
                        pass
        if img is None or wf is None:
            self.blocks[(i, j)] = None
            return
        z = img.astype(np.float32)
        if z.ndim == 3:
            z = z[:, :, 0]
        z[(z < -30000) | ~np.isfinite(z)] = np.nan
        A, D, B, E, C, Fv = wf
        # local coordinates of the outer corner of the top-left pixel; pixel sizes
        self.blocks[(i, j)] = (z, C - A / 2.0 - self.shift[0], Fv - E / 2.0 - self.shift[1], A, -E)

    def __call__(self, x0, y1, w, h, g):
        import cv2
        import numpy as np
        out = np.full((h, w), np.nan, np.float32)
        X = x0 + (np.arange(w) + 0.5) * g
        Y = y1 - (np.arange(h) + 0.5) * g
        for j in range(int(math.floor((y1 - h * g) / self.S)), int(math.floor(y1 / self.S)) + 1):
            for i in range(int(math.floor(x0 / self.S)), int(math.floor((x0 + w * g) / self.S)) + 1):
                if (i, j) not in self.blocks:
                    self._export(i, j)
                b = self.blocks[(i, j)]
                if b is None:
                    continue
                z, bx0, by1, rx, ry = b
                mx = np.broadcast_to(((X - bx0) / rx - 0.5)[None, :], (h, w)).astype(np.float32)
                my = np.broadcast_to(((by1 - Y) / ry - 0.5)[:, None], (h, w)).astype(np.float32)
                smp = cv2.remap(z, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=float("nan"))
                out = np.where(np.isnan(out), smp, out)
        return out.astype(np.float64)


# =====================================================================
#                                run
# =====================================================================
def run_measure(chunk, layer_group, source, params, ui, progress=None, log=print, folder=None):
    """layer_group: shape group (or None = shapes without a group); source: (kind, object, label)."""
    import numpy as np
    from pvpl import morpho3d as m3
    t0 = time.time()
    shapes = chunk.shapes
    scrs = shapes.crs if shapes is not None and shapes.crs is not None else chunk.crs
    gk = _group_key(layer_group)
    items = []
    for sh in shapes:
        if _group_key(sh.group) != gk:
            continue
        pts = _shape_polygon(sh)
        if pts is None:
            continue
        items.append([sh, pts])
    if not items:
        raise RuntimeError("No polygons in the layer.")
    targets = [k for k, (sh, _) in enumerate(items) if (not ui.get("only_selected")) or getattr(sh, "selected", False)]
    if not targets:
        raise RuntimeError("No selected polygons in the layer.")
    wcrs = _work_crs(chunk, scrs, [p for _, p in items])
    allw = [_transform_poly(p, scrs, wcrs) for _, p in items]
    cx = np.mean([np.mean(np.asarray(p)[:, 0]) for p in allw]); cy = np.mean([np.mean(np.asarray(p)[:, 1]) for p in allw])
    shift = (math.floor(cx / 100.0) * 100.0, math.floor(cy / 100.0) * 100.0)
    polys = [np.asarray(p, np.float64) - np.array(shift) for p in allw]
    boxes = [(p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()) for p in polys]
    log("Seals 3D: %d polygons (%d to measure), CRS %s, shift %.0f %.0f" %
        (len(polys), len(targets), getattr(wcrs, "name", wcrs), shift[0], shift[1]))

    def report(frac, text):
        if progress is not None and not progress(frac, text):
            raise Cancelled()

    tmp = tempfile.mkdtemp(prefix="pvpl3d_")
    try:
        kind, obj, slabel = source
        report(0.0, "Reading the surface: %s\n(Metashape shows its own export window)" % slabel)
        if kind == "model":
            surf, sinfo = load_model_surface(chunk, obj, wcrs, shift, [boxes[k] for k in targets], tmp,
                                             params["ring_out_m"] * 1.6 + 0.5, log)
        else:
            surf = DemSurface(chunk, obj, wcrs, shift, tmp, log=log)
            sinfo = {"source": "dem", "dem_res_m": round(surf.res, 4)}
        sinfo["label"] = slabel
        t_meas = time.time()
        r_near = params["ring_out_m"] * 1.6 + 0.3
        fix = bool(params.get("fix_rings", True))

        def measure(k, tpl=None):
            """One seal -> everything kept for the outputs (the heavy grids are not kept)."""
            P = polys[k]
            bx = boxes[k]
            others = [polys[j] for j in range(len(polys)) if j != k and boxes[j][0] < bx[2] + r_near and
                      boxes[j][2] > bx[0] - r_near and boxes[j][1] < bx[3] + r_near and boxes[j][3] > bx[1] - r_near]
            label = items[k][0].label or "seal_%d" % (k + 1)
            try:
                m, prof, dbg = m3.measure_seal(P, others, surf, params, template=tpl)
            except Exception as e:
                log("Seals 3D: %s not measured (%s)" % (label, e))
                m, prof, dbg = {"status": "bad", "flags": "error: %s" % e}, [], None
            m["_k"], m["_label"] = k, label
            it = {"m": m, "prof": [dict(r, label=label) for r in prof], "tile": None, "body": None,
                  "feat": dbg["feat"] if dbg is not None else None}
            if ui.get("qa_png") and dbg is not None:
                it["tile"] = m3.render_qa(dbg, m, label[:24])
            if ui.get("lines3d") and dbg is not None:
                m["_lines"] = m3.seal_lines_3d(dbg, m)
            if ui.get("bodies") and dbg is not None:
                bv, bf, bc = m3.seal_body_mesh(dbg, float(ui.get("body_step_cm", 2.0)) / 100.0)
                if len(bf):
                    it["body"] = (bv, bf, bc)
            return it

        # pass 1: every seal as measured
        span = 0.6 if fix else 0.85
        per = []
        for n, k in enumerate(targets):
            per.append(measure(k))
            if n % 5 == 0 or n == len(targets) - 1:
                el = time.time() - t_meas
                report(0.1 + span * (n + 1) / len(targets),
                       "Measuring seals: %d of %d\nElapsed %d s, remaining ~%d s"
                       % (n + 1, len(targets), time.time() - t0,
                          el / (n + 1) * (len(targets) - n - 1) * (1.3 if fix else 1.0)))
        # pass 2: site ring template -> synthetic rings where a seal differs from it
        tpl, n_fixed, n_whole = None, 0, 0
        if fix:
            tpl = m3.build_ring_template([it["feat"] for it in per], params)
            if tpl is None:
                log("Seals 3D: too few well measured seals for a ring template (need %d); rings not replaced"
                    % m3.RING_MIN_SEALS)
            else:
                redo = []
                for n, it in enumerate(per):
                    if it["feat"] is None or it["m"].get("status") == "bad":
                        continue
                    plan = m3.ring_fix_plan(it["feat"], tpl, params)
                    if plan["replace"].any():
                        redo.append(n)
                    else:
                        m3.annotate_with_plan(it["m"], it["prof"], plan)
                for q, n in enumerate(redo):
                    per[n] = measure(targets[n], tpl)
                    whole = "synthetic_body" in per[n]["m"].get("flags", "")
                    n_whole += int(whole)
                    n_fixed += int(per[n]["m"].get("rings_fixed", 0) > 0 and not whole)
                    if q % 5 == 0 or q == len(redo) - 1:
                        report(0.1 + span + (0.85 - span) * (q + 1) / len(redo),
                               "Synthetic rings from the site template (%d seals): %d of %d seals"
                               % (tpl["n_seals"], q + 1, len(redo)))
                log("Seals 3D: ring template from %d seals; synthetic rings: %d seals in part, %d seals whole"
                    % (tpl["n_seals"], n_fixed, n_whole))
        results = [it["m"] for it in per]
        profiles = [r for it in per for r in it["prof"]]
        tiles = [it["tile"] for it in per if it["tile"] is not None]
        bodies = [it["body"] for it in per if it["body"] is not None]
        if kind == "dem":
            sinfo.update(exports=surf.n_exports, t_export_s=round(surf.t_export, 1))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    report(0.97, "Writing results...")
    stats = {"input_layer": layer_group.label if layer_group is not None else "(no layer)",
             "n_polygons": len(polys), "n_measured": len(results), "t_total_s": round(time.time() - t0, 1),
             "t_measure_s": round(time.time() - t_meas, 1), "surface": sinfo,
             "crs": getattr(wcrs, "name", str(wcrs)), "shift": shift}
    from metashape_plugin import resolution as RES
    stats["scale"] = RES.scale_check(chunk)
    for s in ("ok", "warn", "bad"):
        stats["n_" + s] = sum(1 for m in results if m.get("status") == s)
    for key in ("L_3D_dorsal_m", "L_axis_m", "W_max_m", "H_max_m", "V_hf_m3", "M_est_kg"):
        v = [m[key] for m in results if key in m and m.get("status") != "bad"]
        stats["median_" + key] = round(float(np.median(v)), 4) if v else None
    stats["rings"] = ({"template_seals": tpl["n_seals"], "seals_fixed": n_fixed, "seals_whole": n_whole,
                       "sections_fixed": int(sum(m.get("rings_fixed", 0) for m in results)),
                       "tolerance": params.get("fix_tol"), "whole_tolerance": params.get("fix_whole_tol")}
                      if tpl is not None else
                      {"template_seals": 0, "note": "switched off" if not fix else "too few seals for a template"})
    out = _write_results(chunk, items, results, profiles, tiles, wcrs, shift, params, ui, stats, bodies, log, tpl,
                         folder=folder)
    out["stats"] = stats
    return out


def _fmt(v):
    if isinstance(v, float):
        if v != v:
            return ""
        return "%.4f" % v if abs(v) < 1000 else "%.1f" % v
    return str(v)


def block_inputs(chunk):
    """(newest "Seals ..." layer, active surface) of a block chunk, or None if it has no seal layer yet."""
    layers = [l for l in seal_layers(chunk) if l[1].startswith("Seals") and "coarse" not in l[1].lower()
              and "3D" not in l[1]]
    srcs = surface_sources(chunk)
    if not layers or not srcs:
        return None
    return layers[0], srcs[0]


def measure_blocks(blocks, params, ui, progress=None, log=print):
    """3D measurements in every block chunk (newest "Seals ..." layer on the block's own model), then
    seals3d_all_blocks.csv and profiles_all_blocks.csv with a "block" column (labels 02_seal_5 ...).
    Since 2D kept in each block only the seals of its core, every seal is measured once."""
    stamp = datetime.datetime.now()
    top = results_dir("3D", stamp)
    out, skipped = [], []
    todo = [(b, block_inputs(b)) for b in blocks]
    todo = [(b, x) for b, x in todo if x is not None] or []
    skipped = [b.label for b in blocks if block_inputs(b) is None]
    for k, (blk, (layer, src)) in enumerate(todo):
        def prog(frac, text, k=k, blk=blk):
            return progress is None or progress((k + frac) / float(len(todo)),
                                                "Block %d of %d (%s). %s" % (k + 1, len(todo), blk.label, text))
        res = run_measure(blk, layer[0], src, params, ui, prog, log, folder=os.path.join(top, blk.label))
        res["layer_label"], res["surface_label"] = layer[1], src[2]
        out.append((blk, res))
    merged = {}
    for name, key in (("seals3d_all_blocks.csv", "csv"), ("profiles_all_blocks.csv", "profiles")):
        path = os.path.join(top, name)
        head = None
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            wr = csv.writer(f, delimiter=";")
            for blk, res in out:
                tag = blk.label.split("_")[0]
                if not res.get(key) or not os.path.exists(res[key]):
                    continue
                with open(res[key], encoding="utf-8-sig") as g:
                    rd = csv.reader(g, delimiter=";")
                    h = next(rd, None)
                    if h is None:
                        continue
                    if head is None:
                        head = ["block"] + h
                        wr.writerow(head)
                    li = h.index("label") if "label" in h else None
                    for row in rd:
                        if li is not None and li < len(row):
                            row[li] = "%s_%s" % (tag, row[li])
                        wr.writerow([blk.label] + row)
        merged[key] = path
    n = sum(r["stats"].get("n_measured", 0) for _, r in out)
    with open(os.path.join(top, "run.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "Seals 3D (all blocks)", "time": stamp.isoformat(timespec="seconds"),
                   "project": Metashape.app.document.path or "", "params": params, "skipped": skipped,
                   "blocks": [{"chunk": b.label, "layer": r["layer_label"], "surface": r["surface_label"],
                               "folder": os.path.basename(r["folder"]), "stats": r["stats"]} for b, r in out]},
                  f, ensure_ascii=False, indent=1, default=str)
    return {"blocks": out, "skipped": skipped, "folder": top, "csv": merged.get("csv"),
            "profiles": merged.get("profiles"), "n": n}


def _write_results(chunk, items, results, profiles, tiles, wcrs, shift, params, ui, stats, bodies=(), log=print,
                   tpl=None, folder=None):
    import numpy as np
    from pvpl import morpho3d as m3
    shapes = chunk.shapes
    scrs = shapes.crs if shapes.crs is not None else chunk.crs
    stamp = datetime.datetime.now()
    if folder:                                  # a block of an all-blocks run
        os.makedirs(folder, exist_ok=True)
    else:
        folder = results_dir("3D", stamp)       # all files of this run: <project>_seals/3D_<time>/
    wgs = None
    try:
        wgs = Metashape.CoordinateSystem("EPSG::4326")
    except Exception:
        pass
    rows = []
    for n, m in enumerate(results, 1):
        k = m["_k"]
        pw = np.asarray(_transform_poly(items[k][1], scrs, wcrs))
        x, y = float(pw[:, 0].mean()), float(pw[:, 1].mean())
        lon = lat = float("nan")
        if wgs is not None and _crs_kind(wcrs) in ("projected", "geographic"):
            try:
                lon, lat = _transform_xy([(x, y)], wcrs, wgs)[0]
            except Exception:
                pass
        rows.append([n, m["_label"], "%.3f" % x, "%.3f" % y, "%.8f" % lon, "%.8f" % lat] +
                    [_fmt(m.get(c, "")) for c in m3.COLUMNS])
        if ui.get("write_attrs"):
            sh = items[k][0]
            for a, c, f in (("L3D_m", "L_3D_dorsal_m", "%.3f"), ("Lax_m", "L_axis_m", "%.3f"),
                            ("Wmax_m", "W_max_m", "%.3f"), ("Hmax_m", "H_max_m", "%.3f"),
                            ("V_m3", "V_hf_m3", "%.4f"), ("M_kg", "M_est_kg", "%.1f"),
                            ("fixed3d", "rings_fixed_frac", "%.2f"),
                            ("status3d", "status", "%s"), ("flags3d", "flags", "%s")):
                if c in m:
                    try:
                        sh.attributes[a] = f % m[c]
                    except Exception:
                        pass
    out = {"folder": folder, "csv": os.path.join(folder, "seals3d.csv"),
           "profiles": os.path.join(folder, "profiles.csv"), "png": []}
    with open(out["csv"], "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(["id", "label", "x", "y", "lon", "lat"] + list(m3.COLUMNS))
        wr.writerows(rows)
    with open(out["profiles"], "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(["label", "s_m", "s_rel", "width_m", "height_m", "section_area_m2",
                     "height_raw_m", "height_expected_m", "fixed"])
        for r in profiles:
            wr.writerow([r["label"], "%.3f" % r["s_m"], "%.4f" % r["s_rel"], "%.4f" % r["width_m"],
                         "%.4f" % r["height_m"], "%.5f" % r["section_area_m2"],
                         _fmt(float(r.get("height_raw_m", r["height_m"]))),
                         _fmt(float(r.get("height_expected_m", float("nan")))), int(r.get("fixed", 0))])
    if tpl is not None:
        head, trows = m3.template_table(tpl)
        out["template_csv"] = os.path.join(folder, "ring_template.csv")
        with open(out["template_csv"], "w", newline="", encoding="utf-8-sig") as f:
            wr = csv.writer(f, delimiter=";")
            wr.writerow(head)
            wr.writerows([[_fmt(v) for v in r] for r in trows])
        try:
            out["template_png"] = os.path.join(folder, "ring_template.png")
            _write_png(out["template_png"], m3.render_template(tpl))
        except Exception as e:
            log("Seals 3D: ring template picture not written (%s)" % e)
    if tiles:
        per = 64
        for s in range(0, len(tiles), per):
            p = os.path.join(folder, "qa_%02d.png" % (s // per + 1))
            _write_png(p, m3.qa_sheet(tiles[s:s + per], 8))
            out["png"].append(p)
    if ui.get("lines3d"):
        try:
            out["layers"] = _add_3d_lines(shapes, results, wcrs, scrs, shift, stamp)
        except Exception as e:
            import traceback
            traceback.print_exc()
            log("Seals 3D: 3D lines not created (%s)" % e)
    if ui.get("bodies") and bodies:
        V = np.vstack([b[0] for b in bodies])
        offs = np.cumsum([0] + [len(b[0]) for b in bodies[:-1]])
        F = np.vstack([b[1] + o for b, o in zip(bodies, offs)])
        C = np.vstack([b[2] for b in bodies])
        out["bodies_ply"] = os.path.join(folder, "bodies.ply")
        m3.write_ply(out["bodies_ply"], V + np.array([shift[0], shift[1], 0.0]), F, C, double=True,
                     comment="seal bodies (PV_PL Seals 3D)\ncrs %s" % getattr(wcrs, "name", wcrs))
        out["bodies_faces"] = int(len(F))
        try:
            out["model"] = import_bodies(chunk, V, F, C, wcrs, shift,
                                         "Seals 3D bodies %s" % stamp.strftime("%Y-%m-%d %H:%M"), log)
        except Exception as e:
            import traceback
            traceback.print_exc()
            log("Seals 3D: seal bodies not imported as a model (%s); the PLY file is saved." % e)
    files = sorted(set(os.listdir(folder)) | {"run.json", "summary.txt"})
    with open(os.path.join(folder, "run.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "Seals 3D", "time": stamp.isoformat(timespec="seconds"),
                   "project": Metashape.app.document.path or "", "chunk": chunk.label,
                   "input_layer": stats.get("input_layer"), "params": params,
                   "options": {k: v for k, v in ui.items() if not k.startswith("last_")}, "stats": stats,
                   "layers_3d": out.get("layers"), "bodies_model": out.get("model"),
                   "ring_template": ({"n_seals": tpl["n_seals"], "n_candidates": tpl["n_candidates"],
                                      "site_fatness": round(tpl.get("c_site", 1.0), 3),
                                      "fatness_spread_log": round(tpl.get("c_spread", float("nan")), 3),
                                      "median_seal_L_m": round(tpl["L_med"], 3), "median_seal_W_m": round(tpl["W_med"], 3),
                                      "a_exp": tpl["a_exp"], "s_rel": [round(float(v), 3) for v in tpl["grid"]],
                                      "k_median": [round(float(v), 4) for v in tpl["K"]],
                                      "sigma_log": [round(float(v), 4) for v in tpl["sigma"]]}
                                     if tpl is not None else None),
                   "columns": list(m3.COLUMNS), "files": files},
                  f, ensure_ascii=False, indent=1, default=str)
    return out


LINE_GROUPS = (("outline", "Seals 3D outlines", (255, 255, 0, 255)),
               ("back", "Seals 3D back lines + Hmax", (255, 40, 40, 255)),
               ("sections", "Seals 3D section rings", (255, 0, 255, 255)),
               ("synthetic", "Seals 3D synthetic rings", (255, 140, 0, 255)))   # only if any ring was replaced


def _add_3d_lines(shapes, results, wcrs, scrs, shift, stamp):
    """3D polylines (with heights) in shape groups: visible in the Model view and the Ortho view."""
    import numpy as np
    groups = {}
    any_syn = any(name.endswith("_syn") for m in results for name, _ in (m.get("_lines") or []))
    for key, name, color in LINE_GROUPS:
        if key == "synthetic" and not any_syn:
            continue
        g = shapes.addGroup()
        g.label = "%s %s" % (name, stamp.strftime("%Y-%m-%d %H:%M"))
        try:
            g.color = color
        except Exception:
            pass
        groups[key] = g
    sh0 = np.array([shift[0], shift[1], 0.0])
    geo = _crs_kind(wcrs) == "geographic"
    for m in results:
        lines = m.get("_lines")
        if not lines:
            continue
        ctr = lines[0][1].mean(0) + sh0
        tf = _affine3d(wcrs, scrs, ctr, d=1e-5 if geo else 1.0)
        for name, P in lines:
            Q = tf(np.asarray(P) + sh0)
            sh = shapes.addShape()
            sh.group = groups["outline" if name == "outline" else ("back" if name in ("back", "Hmax") else
                              ("synthetic" if name.endswith("_syn") else "sections"))]
            sh.label = "%s_%s" % (m["_label"], name)
            sh.geometry = Metashape.Geometry.LineString([Metashape.Vector([float(a), float(b), float(c)]) for a, b, c in Q])
    return [g.label for g in groups.values()]


def _model_offset(chunk, model, V_world, crs, n=200):
    """Median distance (m, horizontal) from sampled vertices of an imported model to the expected points."""
    import numpy as np
    verts = model.vertices
    nv = len(verts)
    if nv == 0:
        return None
    T = chunk.transform.matrix
    pts = []
    for i in range(0, nv, max(1, nv // n)):
        g = T.mulp(verts[i].coord)
        if _crs_kind(crs) in ("projected", "geographic") and _crs_kind(chunk.crs) in ("projected", "geographic"):
            g = crs.project(g)
        pts.append((g.x, g.y))
    pts = np.asarray(pts)
    E = V_world[:, :2]
    d = [float(np.min(np.hypot(E[:, 0] - x, E[:, 1] - y))) for x, y in pts]
    return float(np.median(d))


def import_bodies(chunk, V, F, C, wcrs, shift, label, log=print):
    """Import the seal bodies into the chunk as a NEW model (the existing models are kept).
    The position after import is checked; if Metashape treated the shift differently, it is redone."""
    import numpy as np
    from pvpl import morpho3d as m3
    prev = getattr(chunk, "model", None)
    keys0 = set(getattr(m, "key", id(m)) for m in (getattr(chunk, "models", None) or []))
    tmp = tempfile.mkdtemp(prefix="pvpl3d_imp_")
    sh = np.array([shift[0], shift[1], 0.0])
    Vw = V + sh
    try:
        p_loc = os.path.join(tmp, "bodies_local.ply")
        m3.write_ply(p_loc, V, F, C)
        p_abs = os.path.join(tmp, "bodies_abs.ply")
        m3.write_ply(p_abs, Vw, F, C, double=True)
        fmt = _enum("ModelFormat", "ModelFormatPLY")
        model, last = None, None
        for path, sign in ((p_loc, 1.0), (p_loc, -1.0), (p_abs, 0.0)):
            kw = dict(path=path, crs=wcrs, replace_asset=False)
            if fmt is not None:
                kw["format"] = fmt
            if sign:
                kw["shift"] = Metashape.Vector([sign * shift[0], sign * shift[1], 0.0])
            try:
                _call_kw(chunk.importModel, kw, required=("path", "crs", "shift", "replace_asset"), log=log)
            except TypeError as e:
                if "replace_asset" not in str(e):
                    raise
                # older Metashape: import goes into the active model -> make an empty new one active first
                if not hasattr(chunk, "addModel"):
                    raise RuntimeError("this Metashape version cannot add a second model")
                chunk.model = chunk.addModel()
                kw.pop("replace_asset")
                _call_kw(chunk.importModel, kw, required=("path", "crs", "shift"), log=log)
            new = [m for m in (getattr(chunk, "models", None) or []) if getattr(m, "key", id(m)) not in keys0]
            model = new[-1] if new else chunk.model
            for extra in new[:-1]:          # empty helper models
                try:
                    chunk.remove([extra])
                except Exception:
                    pass
            try:
                last = _model_offset(chunk, model, Vw, wcrs)
            except Exception as e:
                log("Seals 3D: position of the imported model not checked (%s)" % e)
                last = None
            if last is None or last < 0.05:
                break
            log("Seals 3D: imported bodies are %.1f m off (shift %s) - importing again" %
                (last, {1.0: "+", -1.0: "-", 0.0: "none"}[sign]))
            try:
                chunk.remove([model])
            except Exception:
                pass
            model = None
        if model is None:
            raise RuntimeError("imported model position does not match (%.1f m)" % (last or -1))
        model.label = label
        _VIEW["site_key"] = getattr(prev, "key", None)
        return label
    finally:
        if prev is not None:
            try:
                chunk.model = prev       # keep the site model active
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


# =====================================================================
#                  switching the 3D (Model) window
# =====================================================================
_VIEW = {"site_key": None}


def _models(chunk):
    ms = list(getattr(chunk, "models", None) or [])
    if not ms and getattr(chunk, "model", None) is not None:
        ms = [chunk.model]
    return ms


def _set_model_view(chunk, model, shapes_on, mode_names):
    """Make `model` the shown model, open the Model view in the given mode, shapes on/off."""
    done = []
    if getattr(chunk, "model", None) is None or getattr(chunk.model, "key", None) != getattr(model, "key", None):
        chunk.model = model
    done.append("model: %s" % model.label)
    mv = getattr(Metashape.app, "model_view", None)
    if mv is None:
        return done + ["(open the Model view tab yourself)"]
    try:
        mv.view_mode = _enum("DataSource", "ModelData")
        done.append("view: model")
    except Exception:
        pass
    try:
        enum = Metashape.Application.ModelView.ModelViewMode
        for name in mode_names:
            if hasattr(enum, name):
                mv.model_view_mode = getattr(enum, name)
                done.append("mode: %s" % name)
                break
    except Exception:
        pass
    try:
        mv.show_shapes = bool(shapes_on)
        done.append("shapes %s" % ("on" if shapes_on else "off"))
    except Exception:
        pass
    return done


def _latest_3d_groups(chunk):
    if chunk.shapes is None:
        return []
    gs = [g for g in chunk.shapes.groups if g.label.startswith("Seals 3D ")]
    if not gs:
        return []
    stamp = max(g.label[-16:] for g in gs)
    return [g for g in gs if g.label.endswith(stamp)]


def _enable_latest_lines(chunk):
    """Show only the newest set of 3D line layers; returns them."""
    groups = _latest_3d_groups(chunk)
    for g in (chunk.shapes.groups if chunk.shapes is not None else []):
        if g.label.startswith("Seals 3D "):
            try:
                g.enabled = g in groups
            except Exception:
                pass
    return groups


def view_site():
    """Site model in the Model view, textured, with the newest 3D seal lines shown."""
    chunk = Metashape.app.document.chunk
    ms = [m for m in _models(chunk) if not (m.label or "").startswith(BODIES_PREFIX)]
    if not ms:
        message("Seals 3D", "No site model in the active chunk.")
        return
    site = next((m for m in ms if getattr(m, "key", None) == _VIEW["site_key"]), ms[0])
    groups = _enable_latest_lines(chunk)
    done = _set_model_view(chunk, site, True, ("ModelViewTextured", "TexturedModelView", "Textured",
                                                 "ModelViewShaded", "ShadedModelView", "Shaded"))
    print("Seals 3D view:", ", ".join(done))
    if not groups:
        message("Seals 3D", "Site model is shown. No 3D seal lines yet: press Measure first.")


def view_bodies():
    """The newest seal-bodies model in the Model view, shaded (vertex colours), with the newest
    3D lines (the section rings wrap the bodies)."""
    chunk = Metashape.app.document.chunk
    ms = [m for m in _models(chunk) if (m.label or "").startswith(BODIES_PREFIX)]
    if not ms:
        message("Seals 3D", "No seal bodies yet: press Measure with "
                      "\"3D model of seal bodies\" switched on.")
        return
    cur = getattr(chunk, "model", None)
    if cur is not None and not (cur.label or "").startswith(BODIES_PREFIX):
        _VIEW["site_key"] = getattr(cur, "key", None)
    body = sorted(ms, key=lambda m: m.label)[-1]
    _enable_latest_lines(chunk)
    done = _set_model_view(chunk, body, True, ("ModelViewShaded", "ShadedModelView", "Shaded"))
    print("Seals 3D view:", ", ".join(done))


# =====================================================================
#                                dialog
# =====================================================================
def show_dialog():
    QtCore, QtWidgets = _qt()
    title = "Seals 3D"
    if not check_deps(title):
        return
    from pvpl.morpho3d import DEFAULTS_3D
    parent = main_window()
    chunk = Metashape.app.document.chunk
    if chunk is None:
        message(title, "No active chunk.", warning=True)
        return
    layers = seal_layers(chunk)
    from metashape_plugin.plugin_build import block_chunks
    blocks = [b for b in block_chunks(Metashape.app.document) if block_inputs(b) is not None]
    sources = surface_sources(chunk)
    has_bodies = any((m.label or "").startswith(BODIES_PREFIX) for m in _models(chunk))
    has_lines = bool(_latest_3d_groups(chunk))
    has_site = any(not (m.label or "").startswith(BODIES_PREFIX) for m in _models(chunk))
    o = load_opts(APP, dict(DEFAULTS_3D, **UI_DEFAULTS))
    action = {"do": None}

    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("Seals 3D: measure seals, 3D lines and bodies (CPU)")
    top = QtWidgets.QVBoxLayout(dlg)

    # --- 3D window
    gv = QtWidgets.QGroupBox("Show in the 3D window (Model view)")
    hv = QtWidgets.QHBoxLayout(gv)
    bt_site = QtWidgets.QPushButton("Site model + seal lines")
    bt_body = QtWidgets.QPushButton("Seal bodies only")
    bt_site.setEnabled(has_site)
    bt_body.setEnabled(has_bodies)
    bt_site.setToolTip("Shows the site model with the newest 3D lines: yellow outlines, red back lines, "
                       "magenta section rings, orange synthetic rings" if has_lines else
                       "Shows the site model (no 3D lines yet)")
    bt_body.setToolTip("Shows the newest \"%s ...\" model, shaded (colour = height above ground), "
                       "with the section rings" % BODIES_PREFIX
                       if has_bodies else "No seal bodies yet - run Measure with \"3D model of seal bodies\" on")
    hv.addWidget(bt_site); hv.addWidget(bt_body); hv.addStretch(1)
    top.addWidget(gv)

    # --- measurement
    gm = QtWidgets.QGroupBox("Measure")
    form = QtWidgets.QFormLayout(gm)
    from metashape_plugin import resolution as RES
    seal_len = RES.seal_length_m()
    lb_res = QtWidgets.QLabel(); lb_res.setWordWrap(True); lb_res.setTextFormat(QtCore.Qt.RichText)
    form.addRow(lb_res)
    cb_layer = QtWidgets.QComboBox()
    for _, label, n in layers:
        cb_layer.addItem("%s  [%d polygons]" % (label, n))
    if layers:
        cb_layer.setCurrentIndex(default_layer_index(layers, o["last_layer"]))
    else:
        cb_layer.addItem("(no polygon layers - run the 2D plugin first)")
    cb_blocks = QtWidgets.QCheckBox("all %d blocks of the model project (%s ... %s): the newest \"Seals\" layer on "
                                    "each block's own model" % (len(blocks), blocks[0].label[:2], blocks[-1].label[:2])
                                    if blocks else "")
    cb_blocks.setVisible(bool(blocks))
    own = bool(layers) and bool(surface_sources(chunk))
    cb_blocks.setChecked(bool(blocks) and (o.get("all_blocks", True) or not own))
    cb_blocks.setEnabled(bool(blocks) and own)
    cb_blocks.setToolTip("2D kept in each block only the seals with the centre in its core, so every seal is measured\n"
                         "once; seals3d_all_blocks.csv and profiles_all_blocks.csv combine the blocks.")
    form.addRow(cb_blocks)
    form.addRow("Seal polygons (2D masks):", cb_layer)
    cb_src = QtWidgets.QComboBox()
    for _, _, label in sources:
        cb_src.addItem(label)
    for i, (_, _, label) in enumerate(sources):
        if o["last_source"] and label == o["last_source"]:
            cb_src.setCurrentIndex(i)
    if not sources:
        cb_src.addItem("(no model and no DEM - Workflow > Build Model)")
    form.addRow("3D surface:", cb_src)
    sp_grid = dspin(0.3, 5, 0.1, 1, o["grid_m"] * 100)
    form.addRow("Height grid cell, cm:", sp_grid)
    sp_rin = dspin(0, 100, 1, 0, o["ring_in_m"] * 100)
    sp_rout = dspin(5, 300, 5, 0, o["ring_out_m"] * 100)
    row = QtWidgets.QHBoxLayout(); row.addWidget(QtWidgets.QLabel("from")); row.addWidget(sp_rin)
    row.addWidget(QtWidgets.QLabel("to")); row.addWidget(sp_rout); row.addStretch(1)
    form.addRow("Ground ring around the seal, cm:", row)
    sp_step = dspin(0.5, 10, 0.5, 1, o["step_m"] * 100)
    form.addRow("Cross-section step, cm:", sp_step)
    sp_den = dspin(500, 1500, 10, 0, o["density_kg_m3"])
    form.addRow("Density for mass estimate, kg/m3:", sp_den)
    cb_sel = QtWidgets.QCheckBox("only selected polygons"); cb_sel.setChecked(o["only_selected"])
    form.addRow(cb_sel)
    cb_attr = QtWidgets.QCheckBox("write results to polygon attributes"); cb_attr.setChecked(o["write_attrs"])
    form.addRow(cb_attr)
    cb_l3d = QtWidgets.QCheckBox("3D lines: outline, back line, closed section rings, Hmax pin")
    cb_l3d.setChecked(o["lines3d"])
    form.addRow(cb_l3d)
    cb_body = QtWidgets.QCheckBox("3D model of seal bodies (new model in the chunk + PLY file)")
    cb_body.setChecked(o["bodies"])
    sp_bstep = dspin(0.5, 10, 0.5, 1, o["body_step_cm"])
    row2 = QtWidgets.QHBoxLayout(); row2.addWidget(cb_body); row2.addStretch(1)
    row2.addWidget(QtWidgets.QLabel("mesh step, cm:")); row2.addWidget(sp_bstep)
    form.addRow(row2)
    cb_fix = QtWidgets.QCheckBox("replace section rings that differ from the site template (synthetic rings)")
    cb_fix.setChecked(o["fix_rings"])
    cb_fix.setToolTip("All seals of the layer give the average course of the section rings for this site.\n"
                      "Where a seal's section is flatter (or higher) than expected for this seal at that place\n"
                      "(its own outline width and fatness), the ring is replaced by a synthetic one; a seal\n"
                      "flattened as a whole gets synthetic rings along the whole body (typical fatness of the site).\n"
                      "The measurements are recomputed; raw values stay in the table (H_max_raw_m, V_hf_raw_m3).")
    sp_tol = dspin(10, 80, 5, 0, o["fix_tol"] * 100)
    sp_tol.setToolTip("Minimum difference of the section height from the expected one. Where the seals of the\n"
                      "site naturally differ more (head, flippers) the tolerance is wider automatically;\n"
                      "upwards it is twice as wide (a poor model flattens a body, it rarely raises it).")
    row3 = QtWidgets.QHBoxLayout(); row3.addWidget(cb_fix); row3.addStretch(1)
    row3.addWidget(QtWidgets.QLabel("by more than, %:")); row3.addWidget(sp_tol)
    form.addRow(row3)
    sp_whole = dspin(5, 90, 5, 0, o["fix_whole_tol"] * 100)
    sp_whole.setToolTip("A seal whose fatness (section heights for its widths, relative to the site template)\n"
                        "is lower than the typical one of the site by more than this is taken as flattened as a\n"
                        "whole: all its rings become synthetic, with the typical fatness of the site.")
    row4 = QtWidgets.QHBoxLayout(); row4.addSpacing(24)
    row4.addWidget(QtWidgets.QLabel("whole seal synthetic if flatter than the site's typical one by more than, %:"))
    row4.addStretch(1); row4.addWidget(sp_whole)
    form.addRow(row4)
    cb_fix.toggled.connect(sp_tol.setEnabled)
    cb_fix.toggled.connect(sp_whole.setEnabled)
    sp_tol.setEnabled(cb_fix.isChecked()); sp_whole.setEnabled(cb_fix.isChecked())
    cb_png = QtWidgets.QCheckBox("save QA pictures (height maps)"); cb_png.setChecked(o["qa_png"])
    form.addRow(cb_png)
    lb = QtWidgets.QLabel(); lb.setWordWrap(True)
    lb.setMinimumHeight(lb.fontMetrics().lineSpacing() * 4 + 6)
    form.addRow(lb)
    top.addWidget(gm)

    # --- buttons
    bottom = QtWidgets.QHBoxLayout()
    bt_reload = QtWidgets.QPushButton("Reload code")
    bt_reload.setToolTip("Re-read the plugin files after an update, without restarting Metashape")
    bt_run = QtWidgets.QPushButton("Measure")
    bt_run.setDefault(True)
    bt_run.setEnabled((bool(layers) and bool(sources)) or bool(blocks))
    bt_close = QtWidgets.QPushButton("Close")
    bottom.addWidget(bt_reload); bottom.addStretch(1); bottom.addWidget(bt_run); bottom.addWidget(bt_close)
    top.addLayout(bottom)

    def refresh(*_):
        try:
            if blocks and cb_blocks.isChecked():
                lb_res.setText("Project resolution: " + RES.check_blocks(
                    blocks, seal_len, need2d=False, surface_of=lambda b: block_inputs(b)[1][:2])[0])
            else:
                src = sources[cb_src.currentIndex()][:2] if sources else None
                lb_res.setText("Project resolution: " + RES.check(chunk, seal_len, surface=src, need2d=False).html())
            cb_layer.setEnabled(not cb_blocks.isChecked())
            cb_src.setEnabled(not cb_blocks.isChecked())
        except Exception as e:
            lb_res.setText("Resolution check failed: %s" % e)
        if blocks and cb_blocks.isChecked():
            lb.setText("Each block is measured on its own model (exported once per block); every seal once, since 2D "
                       "kept in each block the seals of its core.\nseals3d_all_blocks.csv combines the blocks.")
            return
        if not sources:
            lb.setText("A model (mesh) or a DEM of this chunk is needed for 3D measurements.")
            return
        kind = sources[cb_src.currentIndex()][0]
        txt = ("The model is exported once (one Metashape progress window)." if kind == "model" else
               "The DEM is exported in blocks around the seals; a model (mesh) is usually sharper.")
        txt += ("\nSeal bodies are added as a new model; the site model stays shown."
                if cb_body.isChecked() else "")
        lb.setText("Heights are measured above a ground plane fitted in the ring around each seal "
                   "(other seals excluded).\n" + txt)

    def close_with(what):
        action["do"] = what
        dlg.accept() if what == "measure" else dlg.reject()
    cb_src.currentIndexChanged.connect(refresh)
    cb_blocks.toggled.connect(refresh)
    cb_body.toggled.connect(refresh)
    bt_site.clicked.connect(lambda: close_with("view_site"))
    bt_body.clicked.connect(lambda: close_with("view_bodies"))
    bt_reload.clicked.connect(lambda: close_with("reload"))
    bt_run.clicked.connect(lambda: close_with("measure"))
    bt_close.clicked.connect(dlg.reject)
    refresh()
    exec_dialog(dlg)
    if action["do"] == "reload":
        reload_code()
        sys.modules[__name__].show_dialog()
        return
    if action["do"] == "view_site":
        view_site()
        return
    if action["do"] == "view_bodies":
        view_bodies()
        return
    if action["do"] != "measure":
        return
    if sp_rout.value() <= sp_rin.value() + 5:
        message(title, "The outer ring offset must be at least 5 cm larger than the inner one.", warning=True)
        return
    use_blocks = bool(blocks) and cb_blocks.isChecked()
    o["all_blocks"] = cb_blocks.isChecked() if blocks else o.get("all_blocks", True)
    if use_blocks:
        from metashape_plugin.plugin_2d import confirm_blocks
        if not confirm_blocks(blocks, seal_len, title, "Measure anyway", need2d=False,
                              surface_of=lambda b: block_inputs(b)[1][:2]):
            return
        layer = (None, o["last_layer"], 0)
        source = (None, None, o["last_source"])
    else:
        layer = layers[cb_layer.currentIndex()]
        source = sources[cb_src.currentIndex()]
        from metashape_plugin.plugin_2d import confirm_resolution
        if not confirm_resolution(chunk, seal_len, title, "Measure anyway", need2d=False, surface=source[:2]):
            return
    o.update(grid_m=sp_grid.value() / 100.0, ring_in_m=sp_rin.value() / 100.0, ring_out_m=sp_rout.value() / 100.0,
             step_m=sp_step.value() / 100.0, density_kg_m3=sp_den.value(), only_selected=cb_sel.isChecked(),
             write_attrs=cb_attr.isChecked(), lines3d=cb_l3d.isChecked(), bodies=cb_body.isChecked(),
             body_step_cm=sp_bstep.value(), qa_png=cb_png.isChecked(),
             fix_rings=cb_fix.isChecked(), fix_tol=sp_tol.value() / 100.0, fix_whole_tol=sp_whole.value() / 100.0,
             last_layer=layer[1], last_source=source[2])
    save_opts(APP, o)
    params = {k: o[k] for k in DEFAULTS_3D}
    ui = {k: o[k] for k in UI_DEFAULTS}

    prog = make_progress(parent, title)
    prog.show()
    QtWidgets.QApplication.processEvents()

    def progress(frac, text):
        prog.setValue(int(frac * 1000))
        prog.setLabelText(text)
        QtWidgets.QApplication.processEvents()
        return not prog.wasCanceled()

    if use_blocks:
        try:
            allres = measure_blocks(blocks, params, ui, progress)
        except Exception as e:
            prog.finish()
            import traceback
            traceback.print_exc()
            message(title, "Stopped." if isinstance(e, Cancelled) else "Error: %s" % e, warning=True)
            return
        prog.finish()
        per = "\n".join("  %s: %d seals measured (ok %d, warn %d, bad %d) - layer \"%s\", %s" % (
            b.label, r["stats"]["n_measured"], r["stats"]["n_ok"], r["stats"]["n_warn"], r["stats"]["n_bad"],
            r["layer_label"], r["surface_label"]) for b, r in allres["blocks"])
        tt = sum(r["stats"].get("t_total_s", 0) for _, r in allres["blocks"])
        scale = RES.scale_line(RES.pick_scale(r["stats"].get("scale") for _, r in allres["blocks"]))
        msg = ("Measured: %d seals in %d blocks - each seal once (2D kept the seals of each block's core)\n%s%s\n%s\n"
               "Results folder:\n%s\n  seals3d_all_blocks.csv, profiles_all_blocks.csv - all blocks together\n"
               "  <block>\\ - each block: seals3d.csv, profiles.csv, QA pictures, bodies.ply\n\nTime: %.1f min"
               % (allres["n"], len(allres["blocks"]), per,
                  "\n  without a \"Seals\" layer (run 2D first): %s" % ", ".join(allres["skipped"])
                  if allres["skipped"] else "", scale + "\n" if scale else "", allres["folder"], tt / 60.0))
        print(msg)
        write_text(os.path.join(allres["folder"], "summary.txt"), msg)
        show_results(title, msg, allres["folder"])
        return

    try:
        res = run_measure(chunk, layer[0], source, params, ui, progress)
    except Exception as e:
        prog.finish()
        import traceback
        traceback.print_exc()
        message(title, "Stopped." if isinstance(e, Cancelled) else "Error: %s" % e, warning=True)
        return
    prog.finish()
    s = res["stats"]
    med = lambda k, f: (f % s["median_" + k]) if s.get("median_" + k) is not None else "-"
    files = ["seals3d.csv - one row per seal", "profiles.csv - width/height/section every %g cm" % (params["step_m"] * 100)]
    if res["png"]:
        files.append("qa_01.png - height maps for checking (orange strokes = synthetic rings)")
    if res.get("template_csv"):
        files.append("ring_template.png / .csv - the site ring template")
    if res.get("bodies_ply"):
        files.append("bodies.ply - seal bodies (georeferenced)")
    files.append("run.json - parameters, summary.txt - this text")
    rg = s.get("rings", {})
    rings_txt = ("Synthetic rings (template from %d seals): in part %d seals, whole body %d seals\n"
                 % (rg["template_seals"], rg["seals_fixed"], rg["seals_whole"])
                 if rg.get("template_seals") else
                 ("Synthetic rings: not used (%s)\n" % rg.get("note", "")))
    scale = RES.scale_line(s.get("scale"))
    msg = (("Measured: %d seals (ok %d, warn %d, bad %d)\n"
            "Medians: length 3D %s m, width %s m, height %s m, volume %s m3, mass %s kg\n"
            + rings_txt.replace("%", "%%") + (scale.replace("%", "%%") + "\n" if scale else "") + "\n"
            "Results folder:\n%s\n  %s\n\n"
            "In the project: attributes on \"%s\"%s%s\n"
            "Surface: %s\nTime: %.1f min")
           % (s["n_measured"], s["n_ok"], s["n_warn"], s["n_bad"],
              med("L_3D_dorsal_m", "%.2f"), med("W_max_m", "%.2f"), med("H_max_m", "%.2f"),
              med("V_hf_m3", "%.3f"), med("M_est_kg", "%.0f"),
              res["folder"], "\n  ".join(files), layer[1],
              (", 3D lines (%d layers)" % len(res["layers"])) if res.get("layers") else "",
              (", model \"%s\"" % res["model"]) if res.get("model") else
              (", bodies model NOT imported (see Console)" if res.get("bodies_ply") else ""),
              s["surface"].get("label", ""), s["t_total_s"] / 60.0))
    print(msg)
    write_text(os.path.join(res["folder"], "summary.txt"), msg)
    actions = []
    if res.get("layers"):
        actions.append("Show site model + seal lines")
    if res.get("model"):
        actions.append("Show seal bodies")
    choice = show_results(title, msg, res["folder"], actions)
    if choice == "Show site model + seal lines":
        view_site()
    elif choice == "Show seal bodies":
        view_bodies()
