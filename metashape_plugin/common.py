# -*- coding: utf-8 -*-
"""
Shared helpers of the Metashape plugins (plugin_build, plugin_2d, plugin_3d, plugin_scale): Qt, progress window,
settings, coordinate systems, shapes, calling Metashape methods across versions, code reload.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import Metashape  # noqa: E402

DEPS = [("numpy", "numpy"), ("onnxruntime", "onnxruntime"), ("cv2", "opencv-python-headless")]


class Cancelled(Exception):
    """Raised when the user presses Stop."""


# =====================================================================
#                         Qt, windows, settings
# =====================================================================
def _qt():
    try:
        from PySide2 import QtCore, QtWidgets
    except ImportError:
        from PySide6 import QtCore, QtWidgets
    return QtCore, QtWidgets


def _missing_deps():
    miss = []
    for mod, pkg in DEPS:
        try:
            __import__(mod)
        except Exception:
            miss.append(pkg)
    return miss


def main_window():
    _, QtWidgets = _qt()
    app = QtWidgets.QApplication.instance()
    return app.activeWindow() if app else None


def check_deps(title):
    """Message and False if numpy/onnxruntime/opencv are missing in Metashape's Python."""
    miss = _missing_deps()
    if miss:
        _, QtWidgets = _qt()
        QtWidgets.QMessageBox.warning(main_window(), title,
                                      "Missing Python packages: %s.\nRun install_metashape.bat from\n%s\n"
                                      "(as administrator) and restart Metashape." % (", ".join(miss), REPO))
        return False
    return True


def message(title, text, warning=False):
    try:
        _, QtWidgets = _qt()
        fn = QtWidgets.QMessageBox.warning if warning else QtWidgets.QMessageBox.information
        fn(main_window(), title, text)
    except Exception:
        print("%s: %s" % (title, text))


def result_box(title, text, buttons=()):
    """Information box with extra action buttons; returns the text of the pressed one (or None)."""
    _, QtWidgets = _qt()
    box = QtWidgets.QMessageBox(main_window())
    box.setWindowTitle(title)
    box.setIcon(QtWidgets.QMessageBox.Information)
    box.setText(text)
    btns = {box.addButton(b, QtWidgets.QMessageBox.ActionRole): b for b in buttons}
    box.addButton("Close", QtWidgets.QMessageBox.RejectRole)
    exec_dialog(box)
    return btns.get(box.clickedButton())


def results_dir(kind, stamp):
    """New folder for one run: <project folder>/<project name>_seals/<kind>_<YYYY-mm-dd_HH-MM-SS>/.
    Without a saved project: <home>/Seals_results/... Returns the created path."""
    doc_path = Metashape.app.document.path or ""
    if doc_path:
        root = os.path.splitext(doc_path)[0] + "_seals"
    else:
        root = os.path.join(os.path.expanduser("~"), "Seals_results")
    base = os.path.join(root, "%s_%s" % (kind, stamp.strftime("%Y-%m-%d_%H-%M-%S")))
    path, n = base, 1
    while os.path.exists(path):
        n += 1
        path = "%s_%d" % (base, n)
    os.makedirs(path)
    return path


def write_text(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n")


def open_folder(path):
    """Open a folder in Explorer (Windows) / the file manager."""
    try:
        if hasattr(os, "startfile"):
            os.startfile(path)
        else:
            import subprocess
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
    except Exception as e:
        print("Seals: cannot open %s (%s)" % (path, e))


def show_results(title, text, folder, actions=()):
    """Result window: text + "Open results folder" (keeps the window) + extra actions.
    Returns the pressed action text or None."""
    while True:
        choice = result_box(title, text, ["Open results folder"] + list(actions))
        if choice == "Open results folder":
            open_folder(folder)
            continue
        return choice


def load_opts(app_name, defaults):
    """Dialog values remembered between runs (QSettings "PV_PL"/app_name), typed like the defaults."""
    QtCore, _ = _qt()
    st = QtCore.QSettings("PV_PL", app_name)
    out = {}
    for k, v in defaults.items():
        val = st.value(k, v)
        try:
            out[k] = (str(val).lower() in ("1", "true")) if isinstance(v, bool) else type(v)(val)
        except Exception:
            out[k] = v
    return out


def save_opts(app_name, opts):
    QtCore, _ = _qt()
    st = QtCore.QSettings("PV_PL", app_name)
    for k, v in opts.items():
        st.setValue(k, v)


def dspin(lo, hi, step, dec, val):
    _, QtWidgets = _qt()
    s = QtWidgets.QDoubleSpinBox(); s.setRange(lo, hi); s.setSingleStep(step); s.setDecimals(dec); s.setValue(val)
    return s


def exec_dialog(dlg):
    run = dlg.exec_ if hasattr(dlg, "exec_") else dlg.exec
    return run()


def reload_code():
    """Re-read pvpl and plugin files without restarting Metashape (used by the Reload code button)."""
    import importlib
    for name in ("pvpl.models", "pvpl.geometry", "pvpl.readers", "pvpl.pipeline", "pvpl.morpho3d", "pvpl.scale",
                 "pvpl", "metashape_plugin.common", "metashape_plugin.resolution", "metashape_plugin.plugin_2d",
                 "metashape_plugin.plugin_3d", "metashape_plugin.plugin_build", "metashape_plugin.scale_server",
                 "metashape_plugin.plugin_scale"):
        if name in sys.modules:
            importlib.reload(sys.modules[name])
    import metashape_plugin
    metashape_plugin.register()
    print("Seals: plugin code reloaded from", REPO)


def make_progress(parent, title="Seals"):
    """Single progress window: text (3 lines), bar, Stop button; fixed layout, nothing gets cut off."""
    QtCore, QtWidgets = _qt()

    class Progress(QtWidgets.QDialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle(title)
            self.setModal(True)
            self.setMinimumWidth(540)
            lay = QtWidgets.QVBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)
            self.label = QtWidgets.QLabel("Starting...")
            self.label.setWordWrap(True)
            self.label.setMinimumHeight(self.label.fontMetrics().lineSpacing() * 3 + 4)
            self.label.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
            self.bar = QtWidgets.QProgressBar()
            self.bar.setRange(0, 1000)
            self.btn = QtWidgets.QPushButton("Stop")
            self.btn.setMinimumWidth(90)
            self.btn.clicked.connect(self._cancel)
            row = QtWidgets.QHBoxLayout()
            row.addStretch(1)
            row.addWidget(self.btn)
            lay.addWidget(self.label)
            lay.addWidget(self.bar)
            lay.addLayout(row)
            self._canceled = False
            self.adjustSize()

        def _cancel(self):
            self._canceled = True
            self.btn.setEnabled(False)
            self.label.setText("Stopping after the current step...")

        def closeEvent(self, e):  # the window cross works like Stop
            self._cancel()
            e.ignore()

        def setValue(self, v):
            self.bar.setValue(int(v))

        def setLabelText(self, t):
            if not self._canceled:
                self.label.setText(t)

        def wasCanceled(self):
            return self._canceled

        def finish(self):
            self._canceled = True
            self.hide()
            self.deleteLater()

    return Progress()


# =====================================================================
#                 coordinate systems, shapes, Metashape calls
# =====================================================================
def _read_world_file(img_path):
    base = os.path.splitext(img_path)[0]
    for ext in (".tfw", ".tifw", ".tiffw", ".wld"):
        if os.path.exists(base + ext):
            with open(base + ext) as f:
                return [float(x) for x in f.read().split()[:6]]  # A, D, B, E, C, F
    return None


def _is_geographic(crs):
    try:
        w = crs.wkt.strip().upper()
        return w.startswith(("GEOGCS", "GEOGCRS", "GEOGRAPHICCRS"))
    except Exception:
        return False


def _crs_kind(crs):
    if crs is None:
        return None
    try:
        w = crs.wkt.strip().upper()
    except Exception:
        return None
    if w.startswith(("GEOGCS", "GEOGCRS", "GEOGRAPHICCRS")):
        return "geographic"
    if w.startswith(("PROJCS", "PROJCRS", "PROJECTEDCRS")):
        return "projected"
    if w.startswith(("LOCAL_CS", "ENGCRS", "ENGINEERINGCRS")):
        return "local"
    return "other"


def _same_crs(a, b):
    if a is None or b is None:
        return True
    try:
        return a.wkt == b.wkt
    except Exception:
        return False


def _transform_xy(pts, src, dst):
    if _same_crs(src, dst):
        return [(float(x), float(y)) for x, y in pts]
    out = []
    for x, y in pts:
        v = Metashape.CoordinateSystem.transform(Metashape.Vector([float(x), float(y), 0.0]), src, dst)
        out.append((v.x, v.y))
    return out


def _transform_poly(pts, src, dst):
    """Small polygon between CRSs with 3 transform calls: local affine fit at the polygon
    (exact to well below a millimetre over a few metres)."""
    if _same_crs(src, dst) or len(pts) <= 4:
        return _transform_xy(pts, src, dst)
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    d = max(max(xs) - min(xs), max(ys) - min(ys), 1e-12)
    (x0, y0), (x1, y1), (x2, y2) = _transform_xy([(cx, cy), (cx + d, cy), (cx, cy + d)], src, dst)
    ax, ay, bx, by = (x1 - x0) / d, (y1 - y0) / d, (x2 - x0) / d, (y2 - y0) / d
    return [(x0 + ax * (x - cx) + bx * (y - cy), y0 + ay * (x - cx) + by * (y - cy)) for x, y in pts]


def _affine3d(src, dst, center, d=1.0):
    """3D transform src -> dst CRS as a local affine map around `center` (4 transform calls)."""
    import numpy as np
    if _same_crs(src, dst):
        return lambda P: np.asarray(P, np.float64)
    c = np.asarray(center, np.float64)
    pts = [c, c + [d, 0, 0], c + [0, d, 0], c + [0, 0, d]]
    q = [Metashape.CoordinateSystem.transform(Metashape.Vector([float(v) for v in p]), src, dst) for p in pts]
    q = np.array([[v.x, v.y, v.z] for v in q])
    A = np.stack([(q[1] - q[0]) / d, (q[2] - q[0]) / d, (q[3] - q[0]) / d], 1)
    return lambda P: q[0] + (np.asarray(P, np.float64) - c) @ A.T


def _enum(group, name):
    g = getattr(Metashape, group, None)
    v = getattr(g, name, None) if g is not None else None
    return v if v is not None else getattr(Metashape, name, None)


def _call_kw(fn, kw, required=("path",), log=print):
    """Call a Metashape method; drop keyword arguments this Metashape version does not know."""
    kw = dict(kw)
    for _ in range(len(kw) + 1):
        try:
            return fn(**kw)
        except TypeError as e:
            msg = str(e)
            bad = [k for k in kw if k not in required and ("'%s'" % k in msg or '"%s"' % k in msg or k in msg.split())]
            if not bad:
                raise
            for k in bad:
                kw.pop(k, None)
            log("Seals: %s() without %s (not supported by this Metashape version)" % (fn.__name__, ", ".join(bad)))
    return fn(**kw)


def _shape_polygon(sh):
    """Outer ring of a polygon shape as [(x, y), ...] in shapes CRS, or None."""
    try:
        g = sh.geometry
        if g is not None:
            if "Polygon" not in str(g.type) or "Multi" in str(g.type):
                return None
            ring = g.coordinates[0]
            pts = [(float(v[0]), float(v[1])) for v in ring]
        else:
            raise AttributeError
    except Exception:
        try:  # Metashape 1.6-1.7
            if "Polygon" not in str(sh.type):
                return None
            pts = [(float(v[0]), float(v[1])) for v in sh.vertices]
        except Exception:
            return None
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts if len(pts) >= 3 else None


def _group_key(g):
    if g is None:
        return None
    return getattr(g, "key", id(g))


def _write_png(path, img):
    import cv2
    ok, buf = cv2.imencode(".png", img)
    if ok:
        buf.tofile(path)
