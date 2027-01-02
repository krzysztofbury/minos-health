#!/usr/local/bin/python3
"""Answer the cloudflared commands the tunnel release uses, without a tunnel (#273).

The real healthcheck (`tunnel ready`) needs a connected tunnel, so the Docker
smoke runs this stand-in to exercise Compose recreation and health, not
cloudflared itself. A configuration marked `standin: unready` stands for one
the real connector cannot serve (#438).
"""

import http.server
import os
import sys
import time
from pathlib import Path
from typing import override

READY = Path("/tmp/ready")
METRICS = (
    b"# HELP cloudflared_tunnel_total_requests Total requests\n"
    + b"cloudflared_tunnel_total_requests 7\n"
    + b"cloudflared_tunnel_request_errors 0\n"
    + b'cloudflared_tunnel_response_by_code{status_code="200"} 7\n'
    + b"cloudflared_tunnel_ha_connections 4\n"
    + b'build_info{hostname="standin.invalid"} 1\n'
)
variant = os.environ["STANDIN_VARIANT"]
arguments = sys.argv[1:]
if arguments == ["--version"]:
    print(f"cloudflared version {os.environ['STANDIN_VERSION']} (stand-in)")
elif arguments[-1:] == ["run"]:
    # Readiness is decided once at start, like a connector that failed to
    # register: a later control change does not heal a running container.
    refused = Path("/control/refuse-" + variant).exists()
    config = Path("/etc/cloudflared/config.yml")
    if config.is_file() and "standin: unready" in config.read_text():
        refused = True
    if variant != "broken" and not refused:
        READY.touch()
    if config.is_file():

        class MetricsHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path != "/metrics":
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4")
                self.send_header("Content-Length", str(len(METRICS)))
                self.end_headers()
                _ = self.wfile.write(METRICS)

            @override
            def log_message(self, format: str, *args: object) -> None:
                del format, args

        http.server.HTTPServer(("127.0.0.1", 2000), MetricsHandler).serve_forever()
    while True:
        time.sleep(3600)
elif arguments[-1:] == ["ready"]:
    sys.exit(0 if READY.exists() else 1)
elif arguments[-2:] == ["ingress", "validate"]:
    pass
else:
    sys.exit(2)
