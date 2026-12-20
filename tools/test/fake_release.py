"""A release that is not published, offered to the start screen's update from a local server: GET /releases/latest
answers as GitHub's API with one package (and its sha256), GET /<name> serves it.

Why: the start screen's update offers GitHub's latest published release only, so the update set up in the background
(prepare.py --next, launcher_update.cpp) could not be tried end to end before a release carried it.

Usage: uv run tools/test/fake_release.py PACKAGE [--tag v0.1.14] [--port 8765] [--host 127.0.0.1]
         then the program with MKW_UPDATE_API=http://HOST:PORT MKW_UPDATE_AS=0.1.13 (and MKW_LAUNCHER_UPDATE=1 to take
         the offer by itself); another machine (a Windows PC) reaches this one's address with --host 0.0.0.0
"""

import argparse
import hashlib
import json
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("package", type=Path, help="an AppImage or a Windows zip (build/release/...)")
    ap.add_argument("--tag", default="v0.1.14")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--url", help="the address the program reaches this server at (default http://HOST:PORT)")
    a = ap.parse_args()
    pkg = a.package.resolve()
    with pkg.open("rb") as f:
        h = hashlib.file_digest(f, "sha256")
    base = a.url or f"http://{a.host}:{a.port}"
    # the asset named as tools/build/release.py names it: update.py picks it by its suffix
    name = f"mkw-recomp-{a.tag.lstrip('v')}-" + pkg.name.split("-", 3)[-1]
    rel = {"tag_name": a.tag, "draft": False, "prerelease": False,
           "assets": [{"name": name, "size": pkg.stat().st_size, "digest": "sha256:" + h.hexdigest(),
                       "browser_download_url": f"{base}/{name}"}]}  # fmt: skip
    body = json.dumps(rel).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server's name)
            if self.path == "/releases/latest":
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == f"/{name}":
                self.send_response(200)
                self.send_header("Content-Length", str(pkg.stat().st_size))
                self.end_headers()
                with pkg.open("rb") as f:
                    shutil.copyfileobj(f, self.wfile)
            else:
                self.send_error(404)

    print(f"fake release {a.tag}: {name} ({pkg.stat().st_size} bytes) at {base}", flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
