#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


def wait_ready(port: int, process: subprocess.Popen, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("prompt")
    parser.add_argument("--format", default="json")
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--opencode-bin", default="opencode")
    args = parser.parse_args()

    workspace = Path.cwd().resolve()
    os.environ["PWD"] = str(workspace)
    binary = args.opencode_bin
    if os.name == "nt" and binary and not Path(binary).suffix:
        # Windows CreateProcess only appends .exe; resolve the npm .cmd shim explicitly.
        binary = shutil.which(binary) or binary
    elif os.name != "nt" and binary == "opencode":
        found = shutil.which(binary)
        if not found:
            for cand in (
                Path.home() / ".opencode" / "bin" / "opencode",
                Path("/opt/homebrew/bin/opencode"),
                Path("/usr/local/bin/opencode"),
                Path.home() / ".local" / "bin" / "opencode",
            ):
                if cand.is_file() and os.access(cand, os.X_OK):
                    found = str(cand)
                    break
        binary = found or binary
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = secrets.token_urlsafe(24)
    server_env = os.environ.copy()
    server_env["OPENCODE_PASSWORD"] = password
    server = subprocess.Popen(
        [binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
        cwd=workspace,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=server_env,
    )

    def _shutdown_server() -> None:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()

    if os.name != "nt":
        def _handle_sigterm(signum, frame):
            _shutdown_server()
            raise SystemExit(128 + signum)

        signal.signal(signal.SIGTERM, _handle_sigterm)

    try:
        if not wait_ready(port, server):
            print('{"type":"error","error":{"type":"unknown","message":"private server failed to start"}}')
            return 1
        argv = [
            binary,
            "--server",
            f"http://127.0.0.1:{port}",
            "run",
            args.prompt,
            "--format",
            args.format,
        ]
        if args.auto:
            argv.append("--auto")
        if args.model:
            argv.extend(["--model", args.model])
        client_env = os.environ.copy()
        client_env["OPENCODE_PASSWORD"] = password
        return subprocess.run(
            argv,
            cwd=workspace,
            stdin=subprocess.DEVNULL,
            stdout=sys.stdout,
            stderr=sys.stderr,
            env=client_env,
        ).returncode
    finally:
        _shutdown_server()


if __name__ == "__main__":
    raise SystemExit(main())
