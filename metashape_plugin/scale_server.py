# -*- coding: utf-8 -*-
"""
Local page server of the scale transfer check.

It serves one folder (the check page, its data and the picture tiles) to the browser of this computer only
(127.0.0.1) and takes the result the page sends back: POST /save writes result.json into the folder, where
the plugin reads it. Nothing is sent anywhere else.

plugin_scale starts it as a separate process with Metashape's own Python (standard library only):

  python scale_server.py --dir <folder> --token <secret> [--parent <pid>] [--port 0] [--idle 43200]

When it is ready it writes server.json (port, pid) into the folder. It stops by itself when the program that
started it is closed, or when the page has not asked for anything for --idle seconds.
"""
import argparse
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
         ".json": "application/json; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".txt": "text/plain; charset=utf-8", ".csv": "text/csv; charset=utf-8",
         ".jpg": "image/jpeg", ".png": "image/png"}
LOCAL = ("127.0.0.1", "localhost", "::1")
MAX_BODY = 32 * 1024 * 1024
RESULT = "result.json"


def _host(value):
    """Host name of a Host / Origin header value, without the port."""
    v = (value or "").strip().lower()
    if "://" in v:
        v = v.split("://", 1)[1]
    v = v.split("/", 1)[0]
    if v.startswith("["):
        return v[1:].split("]", 1)[0]
    return v.rsplit(":", 1)[0] if ":" in v else v


def make_handler(root, token, state):
    root = os.path.realpath(root)

    class Handler(BaseHTTPRequestHandler):
        server_version = "SealsScale"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):          # quiet: nothing is printed for every tile
            pass

        def _reply(self, code, body=b"", ctype=TYPES[".txt"], cache="no-store"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _allowed(self):
            """Only this computer and only the check page itself: the request names 127.0.0.1 / localhost,
            and it comes from a page of this server or from the address line of the browser. A page of
            any other site cannot read the pictures or the points through the browser."""
            state["last"] = time.time()
            if _host(self.headers.get("Host")) not in LOCAL:
                return False
            site = (self.headers.get("Sec-Fetch-Site") or "none").lower()
            if site not in ("same-origin", "none"):
                opened = (self.headers.get("Sec-Fetch-Mode") == "navigate"
                          and self.headers.get("Sec-Fetch-Dest") == "document" and self.command == "GET")
                if not opened:                       # a link to the page may be followed; nothing else
                    return False
                return urlsplit(self.path).path in ("/", "/index.html")
            for name in ("Origin", "Referer"):
                v = self.headers.get(name)
                if v and _host(v) not in LOCAL:
                    return False
            return True

        def do_GET(self):
            if not self._allowed():
                return self._reply(403, b"forbidden")
            rel = unquote(urlsplit(self.path).path).lstrip("/") or "index.html"
            if rel == "ping":
                return self._reply(200, b'{"ok": true}', TYPES[".json"])
            path = os.path.realpath(os.path.join(root, *rel.split("/")))
            ext = os.path.splitext(path)[1].lower()
            try:
                inside = os.path.commonpath([root, path]) == root
            except ValueError:
                inside = False
            if not inside or ext not in TYPES or not os.path.isfile(path):
                return self._reply(404, b"not found")
            with open(path, "rb") as f:
                body = f.read()
            self._reply(200, body, TYPES[ext], "max-age=86400" if rel.startswith("tiles/") else "no-store")

        do_HEAD = do_GET

        def do_POST(self):
            if not self._allowed():
                return self._reply(403, b"forbidden")
            u = urlsplit(self.path)
            given = parse_qs(u.query).get("t", [""])[0]
            if u.path != "/save" or not hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8")):
                return self._reply(403, b"forbidden")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > MAX_BODY:
                return self._reply(413, b"too large")
            body = self.rfile.read(n)
            try:
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, dict) or not isinstance(data.get("pairs"), list):
                    raise ValueError("no pairs")
            except Exception:
                return self._reply(400, b"bad result")
            tmp = os.path.join(root, RESULT + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, os.path.join(root, RESULT))
            state["saved"] = time.time()
            self._reply(200, b'{"ok": true}', TYPES[".json"])

    return Handler


def make_server(folder, token, port=0):
    state = {"last": time.time(), "saved": 0.0}
    httpd = ThreadingHTTPServer(("127.0.0.1", int(port)), make_handler(folder, token, state))
    httpd.daemon_threads = True
    return httpd, state


def serve_in_thread(folder, token, port=0):
    """Server inside the calling program (used when a separate process cannot be started).
    Returns (server, port); stop it with server.shutdown()."""
    httpd, _ = make_server(folder, token, port)
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    return httpd, httpd.server_address[1]


def _wait_parent(pid, on_gone):
    """Call on_gone() when the process `pid` has ended."""
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        h = k.OpenProcess(0x00100000, False, int(pid))        # SYNCHRONIZE
        if not h:
            return on_gone()
        while k.WaitForSingleObject(h, 2000) == 0x102:        # WAIT_TIMEOUT: still running
            pass
        return on_gone()
    while True:
        try:
            os.kill(int(pid), 0)
        except OSError:
            return on_gone()
        time.sleep(2.0)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Local page server of the scale transfer check (127.0.0.1 only).")
    ap.add_argument("--dir", required=True, help="folder with index.html, data.js and tiles")
    ap.add_argument("--token", required=True, help="secret the page must send with the result")
    ap.add_argument("--parent", type=int, default=0, help="stop when this process ends")
    ap.add_argument("--port", type=int, default=0, help="0 = any free port")
    ap.add_argument("--idle", type=float, default=43200.0, help="stop after this many seconds without requests")
    a = ap.parse_args(argv)
    folder = os.path.abspath(a.dir)
    httpd, state = make_server(folder, a.token, a.port)
    stop = threading.Event()
    if a.parent:
        threading.Thread(target=_wait_parent, args=(a.parent, stop.set), daemon=True).start()
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
    tmp = os.path.join(folder, "server.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"port": httpd.server_address[1], "pid": os.getpid(), "started": time.time()}, f)
    os.replace(tmp, os.path.join(folder, "server.json"))
    while not stop.wait(1.0):
        if time.time() - state["last"] > a.idle:
            break
    httpd.shutdown()
    try:
        os.remove(os.path.join(folder, "server.json"))
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
