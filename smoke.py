"""Run packaged Tk startup and sample parsing with a disposable profile."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

binary = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as home:
    result = Path(home) / "result"
    process = subprocess.Popen(
        [str(binary), "--smoke", str(result)],
        env=dict(os.environ, BANKBRIDGE_HOME=home),
    )
    try:
        assert process.wait(timeout=70) == 0
        assert result.read_text() == "OK"
    finally:
        if process.poll() is None:
            process.kill()
