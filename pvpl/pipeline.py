# -*- coding: utf-8 -*-
"""
Prediction chain: water -> seals on land -> precise contour -> duplicates -> measurements.

The image source is a function
    read(xmin, ymax, w, h, rx, ry) -> np.ndarray (h, w, 4) uint8 RGBA
returning a piece of the orthomosaic: top-left corner (xmin, ymax) in CRS coordinates,
pixel size rx, ry (CRS units), alpha 0 outside the image.

Scales (m/px), all derived from the "typical seal length" seal_len_m:
    r_tile  — scale of the training tiles (seal ~501 px): model 3 runs here;
    r_seal  — YOLO input scale (1024 tile shrunk to 640): model 2;
    r_water — water model scale (10 cm/px by default): model 1.
"""
import math
import os
import time

import numpy as np

from .geometry import (mask_to_polygon, mask_to_polygons, measure, merge_duplicates, near_no_image, point_in_polys,
                       raster_poly)
from .models import RefineModel, SealModel, WaterModel

DEFAULTS = {
    "seal_len_m": 1.3,        # typical seal length on the ground (as outlined in the annotation)
    "conf": 0.35,             # model 2 confidence threshold
    "iou": 0.5,               # mask overlap threshold for duplicate removal
    "min_area_px": 300,       # min YOLO mask area (model 2 input pixels)
    "use_water": True,        # model 1: search on land only
    "water_res_m": 0.10,      # resolution for the water model, m/px
    "land_buffer_m": 3.0,     # buffer around land: windows farther from land are skipped
    "drop_in_water": False,   # True — remove seals in water; False — only flag on_land=0
                              # (the draft model 1 sometimes takes dark seaweed-covered rocks for water)
    "drop_at_edge": True,     # True — remove contours that touch the edge of the image (or a hole in it):
                              # the object is cut there, so it is often not a whole seal and cannot be
                              # measured; False — only flag at_edge=1
    "edge_margin_m": 0.05,    # "touches the edge" = no image closer than this to the contour, m
    "land_layer": True,       # return land polygons (to check model 1)
    "min_water_extent_m": 30, # smaller areas: water model is skipped (not enough context)
    "use_refine": True,       # model 3: refine contours
    "refine_margin_px": 150,  # crop margin around the seal (as in training), r_tile px
    "threads": 0,             # CPU threads (0 = all)
    "block_px": 4000,         # read block size, r_seal px
    "water_block_px": 4096,   # read block size for the water model, r_water px
}

MODEL_FILES = {"water": "water_land.onnx", "seal": "seal_seg.onnx", "refine": "seal_refine.onnx"}


class Cancelled(Exception):
    pass


def plan_grid(raster_w, raster_h, win, max_obj_px, block_target=4000):
    """Windows overlap more than the largest seal, so every seal fits entirely in at least one."""
    overlap = min(int(math.ceil(max_obj_px * 1.15)) + 8, win // 2 + win // 4)
    stride = win - overlap
    nx = max(1, int(math.ceil(max(0, raster_w - win) / float(stride))) + 1)
    ny = max(1, int(math.ceil(max(0, raster_h - win) / float(stride))) + 1)
    k = max(1, int((block_target - win) // stride) + 1)
    return {"win": win, "stride": stride, "overlap": overlap, "nx": nx, "ny": ny, "k": k,
            "raster_w": raster_w, "raster_h": raster_h}


class SealPipeline(object):
    def __init__(self, models_dir, params=None, log=print):
        self.p = dict(DEFAULTS)
        self.p.update(params or {})
        self.log = log
        self.models_dir = models_dir
        th = self.p["threads"]
        sp = os.path.join(models_dir, MODEL_FILES["seal"])
        if not os.path.exists(sp):
            raise FileNotFoundError("Seal model not found: %s" % sp)
        self.seal = SealModel(sp, th)
        wp, rp = os.path.join(models_dir, MODEL_FILES["water"]), os.path.join(models_dir, MODEL_FILES["refine"])
        self.water = WaterModel(wp, th) if self.p["use_water"] and os.path.exists(wp) else None
        self.refiner = RefineModel(rp, th) if self.p["use_refine"] and os.path.exists(rp) else None
        m = self.seal.meta
        self.len_tile_px = float(m.get("seal_len_px_train_tile_median", 501))
        self.max_len_tile_px = float(m.get("seal_len_px_train_tile_max", 843))
        self.tile_to_seal = float(m.get("train_tile_px", 1024)) / float(m.get("train_imgsz", 640))
        self.r_tile = self.p["seal_len_m"] / self.len_tile_px
        self.r_seal = self.r_tile * self.tile_to_seal
        self.r_water = self.p["water_res_m"]

    # ------------------------------------------------------------------
    def describe(self):
        def tag(mdl):
            if mdl is None:
                return "off"
            return os.path.basename(mdl.path) + (" (draft)" if mdl.meta.get("draft") else "")
        return ("Model 1 (water): %s\nModel 2 (seals): %s\nModel 3 (contour): %s\n"
                "Scales: seals %.1f mm/px, contour %.1f mm/px, water %.0f mm/px"
                % (tag(self.water), tag(self.seal), tag(self.refiner),
                   self.r_seal * 1000, self.r_tile * 1000, self.r_water * 1000))

    # ------------------------------------------------------------------
    def run(self, read, extent, units_per_m=(1.0, 1.0), region_polys=None, progress=None):
        """extent = (left, top, right, bottom) in CRS units;
        units_per_m = CRS units per meter in x and y (1, 1 for a metric projection);
        region_polys — polygons (Nx2, CRS units): search only inside them;
        progress(stage, done, total, n_found) -> return False to stop."""
        t0 = time.time()
        left, top, right, bottom = extent
        if region_polys:
            allp = np.vstack(region_polys)
            left, right = max(left, allp[:, 0].min()), min(right, allp[:, 0].max())
            bottom, top = max(bottom, allp[:, 1].min()), min(top, allp[:, 1].max())
        if right <= left or top <= bottom:
            raise ValueError("Empty processing area")
        ux, uy = units_per_m
        self.extent = (left, top, right, bottom)
        stats = {"r_seal_mm": self.r_seal * 1000, "r_tile_mm": self.r_tile * 1000}

        def prog(stage, d, t, n):
            if progress is not None and progress(stage, d, t, n) is False:
                raise Cancelled()

        # ---------- 1. land / water
        land = self._water_stage(read, left, top, right, bottom, ux, uy, prog, stats)
        stats["t_water_s"] = time.time() - t0

        # ---------- 2+3. seals and contour refinement
        t1 = time.time()
        seals = self._seal_stage(read, left, top, right, bottom, ux, uy, land, region_polys, prog, stats)
        stats["t_seals_s"] = time.time() - t1

        # ---------- land polygons for checking
        land_polys = []
        if land is not None and self.p["land_layer"]:
            lm = land["land"]
            for poly in mask_to_polygons(lm, eps=2.0, min_area=max(4, int(2.0 / self.r_water ** 2))):
                land_polys.append(np.stack([land["left"] + (poly[:, 0] + 0.5) * land["rx"],
                                            land["top"] - (poly[:, 1] + 0.5) * land["ry"]], 1))
        stats["t_total_s"] = time.time() - t0
        return {"seals": seals, "land_polys": land_polys, "stats": stats, "describe": self.describe()}

    # ------------------------------------------------------------------
    def _water_stage(self, read, left, top, right, bottom, ux, uy, prog, stats):
        width_m, height_m = (right - left) / ux, (top - bottom) / uy
        if self.water is None:
            stats["water"] = "off"
            return None
        if max(width_m, height_m) < self.p["min_water_extent_m"]:
            stats["water"] = "area smaller than %d m - skipped" % self.p["min_water_extent_m"]
            return None
        rw = self.r_water
        rx, ry = rw * ux, rw * uy
        W, H = int(math.ceil((right - left) / rx)), int(math.ceil((top - bottom) / ry))
        prob = np.zeros((H, W), np.float32)
        cnt = np.zeros((H, W), np.float32)
        valid = np.zeros((H, W), bool)
        win, ov = 1024, 128
        st = win - ov
        xs = list(range(0, max(1, W - ov), st)) or [0]
        ys = list(range(0, max(1, H - ov), st)) or [0]
        total, done = len(xs) * len(ys), 0
        # windows are read in big blocks (one read per block: fewer exports from Metashape)
        kb = max(1, (self.p["water_block_px"] - win) // st + 1)
        for bj in range(0, len(ys), kb):
            for bi in range(0, len(xs), kb):
                wx, wy = xs[bi:bi + kb], ys[bj:bj + kb]
                bx0, by0 = wx[0], wy[0]
                bw = min(W, wx[-1] + win) - bx0
                bh = min(H, wy[-1] + win) - by0
                block = read(left + bx0 * rx, top - by0 * ry, bw, bh, rx, ry)
                for y0 in wy:
                    for x0 in wx:
                        w, h = min(win, W - x0), min(win, H - y0)
                        img = block[y0 - by0:y0 - by0 + h, x0 - bx0:x0 - bx0 + w]
                        v = img[:, :, 3] > 0
                        done += 1
                        if v.mean() > 0.002:
                            rgb = img[:, :, :3].copy()
                            rgb[~v] = 114
                            pr = self.water.land_prob(rgb)
                            prob[y0:y0 + h, x0:x0 + w] += pr * v
                            cnt[y0:y0 + h, x0:x0 + w] += v
                            valid[y0:y0 + h, x0:x0 + w] |= v
                        prog("water", done, total, 0)
        land = (prob > 0.5 * np.maximum(cnt, 1e-6)) & valid
        import cv2
        r = int(round(self.p["land_buffer_m"] / rw))
        buf = cv2.dilate(land.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))) > 0 \
            if r > 0 else land.copy()
        stats["water"] = "land %.0f%% of area" % (100.0 * land.sum() / max(1, valid.sum()))
        return {"land": land, "land_buf": buf, "valid": valid, "left": left, "top": top, "rx": rx, "ry": ry}

    @staticmethod
    def _land_any(land, xmin, ymax, xmax, ymin):
        """Is there land (with buffer) inside the rectangle (CRS units)."""
        if land is None:
            return True
        c0 = int(math.floor((xmin - land["left"]) / land["rx"])); c1 = int(math.ceil((xmax - land["left"]) / land["rx"]))
        r0 = int(math.floor((land["top"] - ymax) / land["ry"])); r1 = int(math.ceil((land["top"] - ymin) / land["ry"]))
        H, W = land["land_buf"].shape
        c0, r0 = max(0, c0), max(0, r0)
        c1, r1 = min(W, max(c1, c0 + 1)), min(H, max(r1, r0 + 1))
        if c0 >= W or r0 >= H:
            return False
        return bool(land["land_buf"][r0:r1, c0:c1].any())

    @staticmethod
    def _on_land(land, x, y):
        if land is None:
            return True
        c = int((x - land["left"]) / land["rx"]); r = int((land["top"] - y) / land["ry"])
        H, W = land["land_buf"].shape
        return bool(0 <= r < H and 0 <= c < W and land["land_buf"][r, c])

    # ------------------------------------------------------------------
    def _seal_stage(self, read, left, top, right, bottom, ux, uy, land, region_polys, prog, stats):
        import cv2
        p = self.p
        rs, rt = self.r_seal, self.r_tile
        k_st = rs / rt                       # r_tile pixels per r_seal pixel (1.6)
        rxs, rys, rxt, ryt = rs * ux, rs * uy, rt * ux, rt * uy
        RW, RH = int(math.ceil((right - left) / rxs)), int(math.ceil((top - bottom) / rys))
        W = self.seal.size
        grid = plan_grid(RW, RH, W, self.max_len_tile_px / k_st, p["block_px"])
        S, nx, ny, kb = grid["stride"], grid["nx"], grid["ny"], grid["k"]
        pad_s = int(math.ceil((p["refine_margin_px"] + 16) / k_st))  # block padding for model 3 crops
        stats.update(windows_total=nx * ny, windows_run=0, blocks_read=0, refined=0, refine_fallback=0,
                     dropped_in_water=0, dropped_at_edge=0, stride=S, overlap=grid["overlap"])

        def win_ok(i, j):
            x0, y0 = left + i * S * rxs, top - j * S * rys
            x1, y1 = x0 + W * rxs, y0 - W * rys
            if region_polys and not any(q[:, 0].max() >= x0 and q[:, 0].min() <= x1 and
                                        q[:, 1].max() >= y1 and q[:, 1].min() <= y0 for q in region_polys):
                return False
            return self._land_any(land, x0, y0, x1, y1)

        seals, done = [], 0
        margin = 3
        for by in range(0, ny, kb):
            for bx in range(0, nx, kb):
                wins = [(i, j) for j in range(by, min(by + kb, ny)) for i in range(bx, min(bx + kb, nx))
                        if win_ok(i, j)]
                n_in_block = (min(by + kb, ny) - by) * (min(bx + kb, nx) - bx)
                if not wins:
                    done += n_in_block
                    prog("seals", done, nx * ny, len(seals))
                    continue
                gx0, gy0 = bx * S - pad_s, by * S - pad_s             # block top-left corner, r_seal px
                bw = (min(bx + kb, nx) - 1 - bx) * S + W + 2 * pad_s
                bh = (min(by + kb, ny) - 1 - by) * S + W + 2 * pad_s
                tw, th = int(round(bw * k_st)), int(round(bh * k_st))  # same block in r_tile px
                bxmin, bymax = left + gx0 * rxs, top - gy0 * rys
                img_t = read(bxmin, bymax, tw, th, rxt, ryt)
                stats["blocks_read"] += 1
                img_s = cv2.resize(img_t, (bw, bh), interpolation=cv2.INTER_AREA)
                found = []
                for (i, j) in wins:
                    x0, y0 = i * S - gx0, j * S - gy0
                    tile = img_s[y0:y0 + W, x0:x0 + W]
                    if tile.shape[0] != W or tile.shape[1] != W:
                        t2 = np.zeros((W, W, 4), np.uint8)
                        t2[:tile.shape[0], :tile.shape[1]] = tile
                        tile = t2
                    v = tile[:, :, 3] > 0
                    done += 1
                    if v.mean() < 0.002:
                        continue
                    rgb = tile[:, :, :3].copy()
                    rgb[~v] = 114
                    stats["windows_run"] += 1
                    for poly, sc in self.seal.predict(rgb, p["conf"], p["iou"], p["min_area_px"]):
                        xa, ya = poly[:, 0].min(), poly[:, 1].min()
                        xb, yb = poly[:, 0].max(), poly[:, 1].max()
                        if (i > 0 and xa <= margin) or (j > 0 and ya <= margin) or \
                           (i < nx - 1 and xb >= W - 1 - margin) or (j < ny - 1 and yb >= W - 1 - margin):
                            continue  # cut by the window edge - complete in a neighbouring window
                        found.append({"poly": poly + [x0, y0], "conf": sc})  # r_seal px within block
                    prog("seals", done, nx * ny, len(seals) + len(found))
                done += n_in_block - len(wins)
                found = merge_duplicates(found, iou_thr=p["iou"])
                for d in found:
                    seals.append(self._finish(d, img_t, k_st, bxmin, bymax, rxt, ryt, stats))
                prog("seals", done, nx * ny, len(seals))
        # duplicates across blocks: in common r_tile pixels
        for s in seals:
            s["gpoly"] = np.stack([(s["world"][:, 0] - left) / rxt, (top - s["world"][:, 1]) / ryt], 1)
        seals = merge_duplicates(seals, key="gpoly", iou_thr=p["iou"])
        out = []
        for s in seals:
            cx, cy = float(s["world"][:, 0].mean()), float(s["world"][:, 1].mean())
            if region_polys and not point_in_polys(cx, cy, region_polys):
                continue
            if s["at_edge"] and p["drop_at_edge"]:
                stats["dropped_at_edge"] += 1
                continue
            s["on_land"] = self._on_land(land, cx, cy)
            if not s["on_land"] and p["drop_in_water"]:
                stats["dropped_in_water"] += 1
                continue
            s.update(measure(s["gpoly"], rt))
            s["x"], s["y"] = cx, cy
            del s["gpoly"]
            out.append(s)
        stats["seals"] = len(out)
        return out

    def _finish(self, d, img_t, k_st, bxmin, bymax, rxt, ryt, stats):
        """Coarse YOLO contour -> (model 3) precise contour -> CRS coordinates."""
        poly_t = d["poly"] * k_st                      # r_tile px within block
        refined, poly_f = False, poly_t
        if self.refiner is not None:
            H, W = img_t.shape[:2]
            m = self.p["refine_margin_px"]
            x0 = int(max(0, math.floor(poly_t[:, 0].min()) - m)); y0 = int(max(0, math.floor(poly_t[:, 1].min()) - m))
            x1 = int(min(W, math.ceil(poly_t[:, 0].max()) + m + 1)); y1 = int(min(H, math.ceil(poly_t[:, 1].max()) + m + 1))
            crop = img_t[y0:y1, x0:x1]
            coarse = raster_poly(poly_t, (y1 - y0, x1 - x0), (x0, y0))
            rgb = crop[:, :, :3].copy()
            rgb[crop[:, :, 3] == 0] = 114
            prob = self.refiner.refine(rgb, coarse)
            mask = (prob > 0.5).astype(np.uint8)
            import cv2
            n, lab = cv2.connectedComponents(mask)
            if n > 1:  # component overlapping the coarse mask the most
                ov = [(np.logical_and(lab == c, coarse > 0).sum(), c) for c in range(1, n)]
                best_ov, best_c = max(ov)
                mask = (lab == best_c).astype(np.uint8)
                a_c, a_m = float(coarse.sum()), float(mask.sum())
                if best_ov > 0.3 * a_c and 0.4 * a_c < a_m < 2.5 * a_c:
                    pf = mask_to_polygon(mask, eps=1.0)
                    if pf is not None:
                        poly_f, refined = pf + [x0, y0], True
            stats["refined" if refined else "refine_fallback"] += 1
        at_edge = near_no_image(img_t[:, :, 3], poly_f, self.p["edge_margin_m"] / self.r_tile)
        world = np.stack([bxmin + (poly_f[:, 0] + 0.5) * rxt, bymax - (poly_f[:, 1] + 0.5) * ryt], 1)
        coarse_world = np.stack([bxmin + (poly_t[:, 0] + 0.5) * rxt, bymax - (poly_t[:, 1] + 0.5) * ryt], 1)
        return {"world": world, "coarse_world": coarse_world, "conf": d["conf"], "refined": refined,
                "at_edge": at_edge}
