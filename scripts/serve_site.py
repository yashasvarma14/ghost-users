"""
Serves the two CampusEats variants locally.

    python scripts/serve_site.py            # A on :8001, B on :8002
    python scripts/serve_site.py --port-a 9001 --port-b 9002

Why two ports instead of /a and /b on one port?
  - localStorage is per-origin (scheme + host + PORT), so the two carts can
    never bleed into each other.
  - The agent's "stay on the starting domain" guardrail compares host:port, so
    a ghost testing A literally can't wander into B.

Both variants also need the files in site/shared (store.js and style.css), so
the handler maps /shared/... to that folder and everything else to the
variant's own folder.

Other code (the experiment runner, the dashboard) can call
ensure_servers_running() to start these in background threads instead of
making you open a second terminal.
"""


import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run from anywhere: make the repo root importable

import argparse
import socket
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SITE_DIR = Path(__file__).resolve().parent.parent / "store"
SHARED_DIR = SITE_DIR / "shared"
DEFAULT_PORTS = {"A": 8001, "B": 8002}
VARIANT_DIRS = {"A": SITE_DIR / "variant_a", "B": SITE_DIR / "variant_b"}


class VariantHandler(SimpleHTTPRequestHandler):
    """Static file handler that also serves /shared/* from the shared folder."""

    quiet = True

    def translate_path(self, path):
        if path.startswith("/shared/"):
            # Temporarily point the handler at the shared folder and let the
            # standard library do the safe path joining (it blocks ../ tricks).
            original = self.directory
            self.directory = str(SHARED_DIR)
            try:
                return super().translate_path(path[len("/shared"):])
            finally:
                self.directory = original
        return super().translate_path(path)

    def end_headers(self):
        # No caching: when I edit a page I want the next run to see it.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        if not self.quiet:
            super().log_message(fmt, *args)


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


class BusyServer(ThreadingHTTPServer):
    # The default backlog is 5 queued connections. Five ghosts loading pages in parallel (photos,
    # script, styles) overflowed it and got "connection refused", which looked like a broken site.
    request_queue_size = 128
    daemon_threads = True


def make_server(variant: str, port: int, quiet: bool = True) -> ThreadingHTTPServer:
    handler = partial(VariantHandler, directory=str(VARIANT_DIRS[variant]))
    VariantHandler.quiet = quiet
    return BusyServer(("127.0.0.1", port), handler)


def variant_url(variant: str, port: int | None = None) -> str:
    port = port or DEFAULT_PORTS[variant]
    return f"http://localhost:{port}/index.html"


def ensure_servers_running(ports: dict | None = None, quiet: bool = True) -> dict:
    """Start any variant server that isn't already up, in daemon threads.

    If a port is already taken I assume it's a copy of this server someone
    started in another terminal and just reuse it.
    Returns {"A": url, "B": url}.
    """
    ports = ports or DEFAULT_PORTS
    for variant, port in ports.items():
        if port_in_use(port):
            continue
        server = make_server(variant, port, quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return {v: variant_url(v, p) for v, p in ports.items()}


def main():
    parser = argparse.ArgumentParser(description="Serve CampusEats variants A and B.")
    parser.add_argument("--port-a", type=int, default=DEFAULT_PORTS["A"])
    parser.add_argument("--port-b", type=int, default=DEFAULT_PORTS["B"])
    parser.add_argument("--verbose", action="store_true", help="log every request")
    args = parser.parse_args()

    ports = {"A": args.port_a, "B": args.port_b}
    for variant, port in ports.items():
        if port_in_use(port):
            raise SystemExit(f"Port {port} is already in use (is the server already running?)")

    urls = ensure_servers_running(ports, quiet=not args.verbose)
    print("CampusEats is running:")
    print(f"  Variant A (clean):  {urls['A']}")
    print(f"  Variant B (flawed): {urls['B']}")
    print("Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
