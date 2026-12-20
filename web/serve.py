"""Serve the built PWA on loopback with its deployment path."""

from __future__ import annotations

import argparse
from contextlib import suppress
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "dist" / "web"


class PreviewServer(ThreadingHTTPServer):
    # Two browser contexts can both precache the site on their first visit.
    request_queue_size = 64


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not (SITE / "gomoku" / "index.html").is_file():
        parser.exit(1, "Build first: uv run --locked python web/build.py\n")
    handler = partial(SimpleHTTPRequestHandler, directory=SITE)
    with PreviewServer(("127.0.0.1", args.port), handler) as server:
        print(f"Preview: http://127.0.0.1:{server.server_port}/gomoku/", flush=True)
        with suppress(KeyboardInterrupt):
            server.serve_forever()


if __name__ == "__main__":
    main()
