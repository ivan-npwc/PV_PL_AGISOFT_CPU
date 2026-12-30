#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prediction on a plain image - without Metashape. For checking models and tuning parameters.

Image: a tile, a drone frame or a crop of an orthomosaic (JPG/PNG/TIF).
The pixel size of the image must be known:
  --res-mm 5          image is 5 mm/px
  --tile              image is at training-tile scale (seal ~500 px on a 1024 tile)

Examples:
  python tools/predict_image.py tile.jpg --tile
  python tools/predict_image.py frame.jpg --res-mm 12 --only-water
  python tools/predict_image.py ortho_crop.tif --res-mm 6 --conf 0.3 --out results

Output (in --out folder): <name>_pred.jpg (picture), <name>_pred.json and <name>_pred.csv.
Picture: water tinted blue, yellow - coarse contour (model 2),
magenta - precise contour (model 3), orange - refinement failed (coarse contour kept).
"""
import argparse
import csv
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def imread(path):
    import cv2
    import numpy as np
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise SystemExit("Cannot read %s" % path)
    if img.dtype != np.uint8:
        img = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    return np.ascontiguousarray(img[:, :, 2::-1]) if img.shape[2] >= 3 else img  # -> RGB


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--res-mm", type=float, help="image pixel size, mm")
    g.add_argument("--tile", action="store_true", help="image is at training-tile scale")
    ap.add_argument("--models", default=os.path.join(ROOT, "models"))
    ap.add_argument("--seal-len-m", type=float, default=1.3)
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--water-res-mm", type=float, default=100)
    ap.add_argument("--no-water", action="store_true")
    ap.add_argument("--drop-in-water", action="store_true", help="remove seals in water (default: only flag on_land=0)")
    ap.add_argument("--drop-at-edge", action="store_true",
                    help="remove contours that touch the image border, as the plugin does at the edge of the "
                         "orthomosaic (default: only flag at_edge=1)")
    ap.add_argument("--no-refine", action="store_true")
    ap.add_argument("--only-water", action="store_true", help="only model 1 (land/water)")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    import cv2
    import numpy as np
    from pvpl import SealPipeline
    from pvpl.readers import ImageReader

    rgb = imread(args.image)
    params = {"seal_len_m": args.seal_len_m, "conf": args.conf, "use_water": not args.no_water,
              "water_res_m": args.water_res_mm / 1000.0, "drop_in_water": args.drop_in_water,
              "drop_at_edge": args.drop_at_edge,
              "use_refine": not args.no_refine, "threads": args.threads}
    pipe = SealPipeline(args.models, params)
    res_m = pipe.r_tile if args.tile else args.res_mm / 1000.0
    reader = ImageReader(rgb, res_m)
    print(pipe.describe())
    print("Image %dx%d, %.2f mm/px (%.1f x %.1f m)" % (rgb.shape[1], rgb.shape[0], res_m * 1000,
                                                       rgb.shape[1] * res_m, rgb.shape[0] * res_m))
    t0 = time.time()

    def progress(stage, done, total, n):
        if done == total or done % 10 == 0:
            print("  %s: %d/%d, found %d" % (stage, done, total, n), flush=True)

    if args.only_water:
        if pipe.water is None:
            raise SystemExit("No water model in %s" % args.models)
        pipe.p["min_water_extent_m"] = 0
        st = {}
        land = pipe._water_stage(reader, *reader.extent, 1.0, 1.0, lambda *a: None, st)
        result = {"seals": [], "land_polys": [], "stats": st}
        land_full = cv2.resize(land["land"].astype(np.uint8), (rgb.shape[1], rgb.shape[0]),
                               interpolation=cv2.INTER_NEAREST) > 0
    else:
        result = pipe.run(reader, reader.extent, progress=progress)
        land_full = None
        if result["land_polys"]:
            land_full = np.zeros(rgb.shape[:2], np.uint8)
            for p in result["land_polys"]:
                cv2.fillPoly(land_full, [np.round(np.stack([p[:, 0] / res_m, -p[:, 1] / res_m], 1)).astype(np.int32)], 1)
            land_full = land_full > 0
    print("Done in %.1f s: %s" % (time.time() - t0, result["stats"]))

    # --- picture
    vis = rgb[:, :, ::-1].copy()
    if land_full is not None:
        water = ~land_full
        vis[water] = (0.55 * vis[water] + 0.45 * np.array([255, 160, 0])).astype(np.uint8)
    lw = max(1, int(round(min(rgb.shape[:2]) / 400)))
    to_px = lambda w: np.round(np.stack([w[:, 0] / res_m, -w[:, 1] / res_m], 1)).astype(np.int32)
    rows = []
    for n, s in enumerate(result["seals"], 1):
        cv2.polylines(vis, [to_px(s["coarse_world"])], True, (0, 230, 255), lw)
        cv2.polylines(vis, [to_px(s["world"])], True, (255, 0, 255) if s["refined"] else (0, 140, 255), lw + 1)
        c = to_px(s["world"]).mean(0).astype(int)
        cv2.putText(vis, "%d: %.2f %.2fm" % (n, s["conf"], s["length_m"]), (int(c[0]) - 40, int(c[1])),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4 * lw + 0.3, (255, 255, 255), lw)
        rows.append({"id": n, "x_px": round(float(c[0]), 1), "y_px": round(float(c[1]), 1),
                     "conf": round(s["conf"], 3), "length_m": round(s["length_m"], 3),
                     "width_m": round(s["width_m"], 3), "area_m2": round(s["area_m2"], 4),
                     "refined": int(s["refined"]), "on_land": int(s["on_land"]), "at_edge": int(s["at_edge"]),
                     "polygon_px": to_px(s["world"]).tolist()})
    out_dir = args.out or os.path.dirname(os.path.abspath(args.image))
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, os.path.splitext(os.path.basename(args.image))[0] + "_pred")
    cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tofile(base + ".jpg")
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump({"image": args.image, "res_mm": res_m * 1000, "stats": result["stats"], "seals": rows},
                  f, ensure_ascii=False, indent=1)
    with open(base + ".csv", "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(["id", "x_px", "y_px", "conf", "length_m", "width_m", "area_m2", "refined", "on_land", "at_edge"])
        for r in rows:
            wr.writerow([r[k] for k in ("id", "x_px", "y_px", "conf", "length_m", "width_m", "area_m2",
                                        "refined", "on_land", "at_edge")])
    print("Seals: %d. Files: %s.jpg / .json / .csv" % (len(rows), base))


if __name__ == "__main__":
    main()
