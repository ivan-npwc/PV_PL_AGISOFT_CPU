# -*- coding: utf-8 -*-
"""
Installation check: packages, models, CPU speed, 3D measurements, scale transfer. No Metashape and no data needed.
Run with any Python that has numpy/onnxruntime/opencv (including Metashape's built-in one):
  python tools/selfcheck.py [models_folder]
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    print("Python", sys.version.split()[0])
    ok = True
    for mod in ("numpy", "onnxruntime", "cv2"):
        try:
            m = __import__(mod)
            print("  %-12s %s" % (mod, getattr(m, "__version__", "?")))
        except Exception as e:
            print("  %-12s MISSING (%s)" % (mod, e)); ok = False
    if not ok:
        print("Missing packages - see install_metashape.bat"); return 1
    import numpy as np
    from pvpl.models import RefineModel, SealModel, WaterModel
    d = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "models")
    print("Models:", d, "| CPU cores:", os.cpu_count())
    rng = np.random.default_rng(0)
    for cls, fn, shape in ((WaterModel, "water_land.onnx", (512, 512)),
                           (SealModel, "seal_seg.onnx", None),
                           (RefineModel, "seal_refine.onnx", (640, 640))):
        p = os.path.join(d, fn)
        if not os.path.exists(p):
            print("  %-18s file not found" % fn); ok = ok and fn != "seal_seg.onnx"; continue
        try:
            m = cls(p)
            if cls is SealModel:
                img = rng.integers(0, 255, (m.size, m.size, 3), dtype=np.uint8)
                t = time.time(); m.predict(img)
            elif cls is WaterModel:
                img = rng.integers(0, 255, shape + (3,), dtype=np.uint8)
                t = time.time(); m.land_prob(img)
            else:
                img = rng.integers(0, 255, shape + (3,), dtype=np.uint8)
                t = time.time(); m.refine(img, np.zeros(shape, np.uint8))
            meta = m.meta
            q = meta.get("val_metrics") or {k: v for k, v in meta.items() if k.startswith("val_")}
            print("  %-18s OK, %.2f s per window%s  %s" % (fn, time.time() - t,
                  " (draft)" if meta.get("draft") else "", q))
        except Exception as e:
            print("  %-18s ERROR: %s" % (fn, e)); ok = False
    try:  # 3D measurements: synthetic half-ellipsoid seal on a tilted plane
        from pvpl.morpho3d import synthetic_check
        t = time.time()
        m, exp = synthetic_check()
        worst = max(abs(m[k] - v) / abs(v) for k, v in exp.items())
        print("  3D measurements     %s, %.2f s  (L %.3f/%.3f W %.3f/%.3f H %.3f/%.3f V %.4f/%.4f m3)"
              % ("OK" if worst < 0.05 else "CHECK", time.time() - t, m["L_axis_m"], exp["L_axis_m"],
                 m["W_max_m"], exp["W_max_m"], m["H_max_m"], exp["H_max_m"], m["V_hf_m3"], exp["V_hf_m3"]))
        ok = ok and worst < 0.05
    except Exception as e:
        print("  3D measurements     ERROR: %s" % e); ok = False
    try:  # scale transfer: the same ground enlarged by 3 % and turned must give the scale 1.03 back
        from pvpl.scale import synthetic_check as scale_check
        t = time.time()
        got, exp, n = scale_check()
        good = abs(got / exp - 1) < 0.002
        print("  Scale transfer      %s, %.2f s  (scale %.4f/%.4f by %d control points)"
              % ("OK" if good else "CHECK", time.time() - t, got, exp, n))
        ok = ok and good
    except Exception as e:
        print("  Scale transfer      ERROR: %s" % e); ok = False
    try:  # judgement of the scale: error up to 5 % is good; rods that disagree or a rough transfer decide nothing
        from pvpl.scale import judge, rods_spread
        want = [((1.006, 1.1, 0.7), True), ((0.954, 2.1, 2.8), True), ((1.138, 1.8, 2.9), False), ((0.603, 2.1, 2.2), False),
                ((1.02, 8.1, 1.0), None), ((1.02, 1.1, 4.1), None), ((1.03, None, None), True)]
        good = all(judge(*a)["ok"] is b for a, b in want) and abs(rods_spread(1.094, 0.0886) - 8.1) < 0.01
        print("  Scale judgement     %s" % ("OK" if good else "CHECK"))
        ok = ok and good
    except Exception as e:
        print("  Scale judgement     ERROR: %s" % e); ok = False
    print("All OK" if ok else "There are errors")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
