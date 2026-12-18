"""Exercise the real packaged update channel, using only a local CI archive."""

import hashlib, os, sys, tempfile
from pathlib import Path
from unittest.mock import patch
import updates

archive = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as home, patch.dict(
    os.environ, BANKBRIDGE_HOME=home, LAKESIDE_TEST_UPDATE="1"
):
    updates.ROOT = Path(home) / "updates"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with patch.object(updates, "fetch", lambda url: archive.open("rb")):
        folder = updates.stage(
            (updates.VERSION, "local", digest, archive.stat().st_size)
        )
    child = updates.activate(folder)
    assert (updates.ROOT / "active").read_text() == folder.name
    assert child.wait(timeout=60) == 0
