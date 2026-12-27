"""The layer's and the viewer's own JavaScript, run by node in a fake page (probar-vcp.js and probar-viewer.js, with
the files they read). Skipped where node is not installed."""

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("probe", ["probar-vcp.js", "probar-viewer.js"])
def test_the_probe_passes(probe):
    done = subprocess.run([NODE, str(HERE / probe)], cwd=HERE, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
