"""Exercise the packaged app over loopback, including a multipart sample import."""

import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time

binary = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as home:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [str(binary)],
        env=dict(
            os.environ, NO_BROWSER="1", BANKBRIDGE_HOME=home, BRIDGE_PORT=str(port)
        ),
    )
    try:
        for _ in range(120):
            if process.poll() is not None:
                raise RuntimeError("Startup failed")
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/")
                page = conn.getresponse().read()
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError("Server startup timeout")
        token = re.search(rb'name="token" content="([a-f0-9]+)"', page)[1].decode()
        for path in ["app.js", "style.css", "sample.xlsx"]:
            conn.request("GET", "/static/" + path)
            response = conn.getresponse()
            data = response.read()
            assert response.status == 200 and data
        body = (
            b'--sample\r\nContent-Disposition: form-data; name="file"; filename="demo.xlsx"\r\n\r\n'
            + data
            + b"\r\n--sample--\r\n"
        )
        conn.request(
            "POST",
            "/api/preview",
            body,
            {"Content-Type": "multipart/form-data; boundary=sample", "X-Bridge": token},
        )
        result = json.loads(conn.getresponse().read())
        assert len(result["rows"]) == 3 and not result["issues"], result
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)])
        else:
            process.terminate()
        process.wait(timeout=20)
