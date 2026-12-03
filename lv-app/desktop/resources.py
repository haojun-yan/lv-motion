"""Process-private loopback transport for built assets and large binary resources."""
import json
import mimetypes
import secrets
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import numpy as np

DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


def pack_mesh(mesh):
    points = np.asarray(mesh["positions"], dtype="<f8").ravel()
    indices = np.asarray(mesh["indices"], dtype="<u4").ravel()
    return struct.pack("<II", points.size, indices.size) + points.tobytes() + indices.tobytes()


class Resources:
    def __init__(self, resource, upload=None):
        self.token = secrets.token_urlsafe(32)
        prefix = "/" + self.token + "/"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, data, mime):
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
                self.end_headers()
                self.wfile.write(data)

            def dispatch(self, posting=False):
                url = urlsplit(self.path)
                host = f"127.0.0.1:{self.server.server_port}"
                if (self.headers.get("Host") != host or not url.path.startswith(prefix)
                        or (posting and self.headers.get("Origin") != "http://" + host)):
                    self.send_error(404)
                    return
                route = unquote(url.path[len(prefix):])
                try:
                    if posting:
                        if not upload or route != "data/frame":
                            self.send_error(404)
                            return
                        length = int(self.headers.get("Content-Length", -1))
                        if not 0 < length <= 10_000_000:
                            raise ValueError("Invalid frame length.")
                        index = int(parse_qs(url.query)["index"][0])
                        upload(index, self.rfile.read(length))
                        self.reply(200, b"ok", "text/plain")
                    elif route.startswith("data/"):
                        params = {k: v[0] for k, v in parse_qs(url.query).items()}
                        data, mime = resource(route[5:], params)
                        self.reply(200, data, mime)
                    else:
                        path = (DIST / (route or "index.html")).resolve()
                        if not path.is_relative_to(DIST.resolve()) or not path.is_file():
                            self.send_error(404)
                            return
                        mime = {".js": "text/javascript", ".woff2": "font/woff2"}.get(path.suffix)
                        self.reply(200, path.read_bytes(), mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                except (ConnectionError, BrokenPipeError):
                    pass
                except Exception as exc:
                    self.reply(400, json.dumps({"error": str(exc)}).encode(), "application/json")

            def do_GET(self):
                self.dispatch()

            def do_POST(self):
                self.dispatch(True)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{prefix}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
