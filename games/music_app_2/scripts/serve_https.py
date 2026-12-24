"""Serve the app over HTTPS on the local network so phones allow camera access.

Uses a self-signed certificate, so the browser shows a warning to accept once.
Service workers refuse self-signed certificates, so offline caching is inactive.
"""

import argparse
import functools
import http.server
import re
import ssl
import subprocess
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
CERT_DIR = Path.home() / ".cache" / "music-app-2"


def local_ips() -> list[str]:
    """Return this machine's IPv4 addresses, private LAN addresses first."""
    out = subprocess.run(["ifconfig"], capture_output=True, text=True, check=True).stdout
    ips = re.findall(r"^\s*inet (\d+\.\d+\.\d+\.\d+)", out, re.MULTILINE)
    ips = [ip for ip in dict.fromkeys(ips) if not ip.startswith("127.")]
    return sorted(ips, key=lambda ip: not ip.startswith("192.168."))


def ensure_cert(ips: list[str]) -> tuple[Path, Path]:
    name = "-".join(ips) or "localhost"
    cert, key = CERT_DIR / f"{name}.pem", CERT_DIR / f"{name}.key"
    if not cert.exists():
        CERT_DIR.mkdir(parents=True, exist_ok=True)
        san = ",".join([f"IP:{ip}" for ip in ips] + ["DNS:localhost"])
        subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365",
                "-keyout", str(key), "-out", str(cert),
                "-subj", "/CN=music-app-2", "-addext", f"subjectAltName={san}",
            ],
            check=True,
            capture_output=True,
        )
    return cert, key


class IsolatedHandler(http.server.SimpleHTTPRequestHandler):
    """Serves files with cross-origin isolation headers so onnxruntime can use threads."""

    def end_headers(self) -> None:
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        super().end_headers()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8443)
    args = parser.parse_args()

    ips = local_ips()
    cert, key = ensure_cert(ips)
    handler = functools.partial(IsolatedHandler, directory=str(APP_DIR))
    server = http.server.ThreadingHTTPServer(("0.0.0.0", args.port), handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=cert, keyfile=key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    print("Open one of these on your phone (same Wi-Fi) and accept the certificate warning:")
    for ip in ips:
        print(f"  https://{ip}:{args.port}/?debug")
    server.serve_forever()


if __name__ == "__main__":
    main()
