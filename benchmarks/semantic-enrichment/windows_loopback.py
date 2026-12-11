"""Allow the WSL benchmark to call a dedicated Ollama on Windows loopback."""

from __future__ import annotations

import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, curl: Path, port: int, **kwargs):
        self.curl = curl
        self.port = port
        super().__init__(*args, **kwargs)

    def reply(self, data: bytes | None = None) -> None:
        url = f"http://127.0.0.1:{self.port}{self.path}"
        command = [str(self.curl), "--silent", "--show-error", "--fail", "--noproxy", "*",
                   "--max-time", "170", url]
        if data is not None:
            command.extend(("--header", "Content-Type: application/json", "--data-binary", "@-"))
        reply = subprocess.run(command, input=data, capture_output=True, check=False)
        if reply.returncode:
            self.send_error(502, "Windows loopback request failed")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply.stdout)))
        self.end_headers()
        self.wfile.write(reply.stdout)

    def do_GET(self) -> None:
        if self.path in ("/api/tags", "/api/version", "/api/ps"):
            self.reply()
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        if self.path != "/api/chat":
            self.send_error(404)
            return
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or not 0 < int(length) <= 16000:
            self.send_error(400)
            return
        self.reply(self.rfile.read(int(length)))

    def log_message(self, *args) -> None:
        # Corpus data is passed only on stdin and never logged by the relay.
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--curl-exe", type=Path, required=True)
    parser.add_argument("--windows-port", required=True, type=int)
    parser.add_argument("--wsl-port", required=True, type=int)
    args = parser.parse_args()

    callback = partial(Handler, curl=args.curl_exe.resolve(strict=True), port=args.windows_port)
    with HTTPServer(("127.0.0.1", args.wsl_port), callback) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
