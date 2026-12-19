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

# 3.6 was the first installed updater. Exercise it against this exact archive.
import importlib.util

for source, expected in [
    ("previous", "3.6.0"),
    ("from39", "3.9.0"),
    ("from46", "4.6.0"),
    ("from49", "4.9.0"),
    ("from56", "5.6.0"),
    ("from561", "5.6.1"),
]:
    spec = importlib.util.spec_from_file_location(
        "previous_updater", source + "/updates.py"
    )
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    assert old.VERSION == expected
    with tempfile.TemporaryDirectory() as home, patch.dict(
        os.environ, BANKBRIDGE_HOME=home, LAKESIDE_TEST_UPDATE="1"
    ):
        old.ROOT = Path(home) / "updates"
        with patch.object(old, "fetch", lambda url: archive.open("rb")):
            folder = old.stage(
                (updates.VERSION, "local", digest, archive.stat().st_size)
            )
        child = old.activate(folder)
        assert (old.ROOT / "active").read_text() == folder.name
        assert child.wait(timeout=60) == 0
