"""The serve tool names the edge's real port (gate finding: no fixed port in a file that never reads
ECH0_BRIDGE_PORT): 8767 by default, the variable's value in a set on other ports."""

import os
import subprocess
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[4]
SDK = PLUGIN.parents[1] / "sdk" / "python"


def _description(port: str | None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "ECH0_BRIDGE_PORT"}
    if port is not None:
        env["ECH0_BRIDGE_PORT"] = port
    env["PYTHONPATH"] = os.pathsep.join([str(PLUGIN), str(SDK)])
    code = "from backend.features.serve.tool import DESCRIPCION; print(DESCRIPCION)"
    return subprocess.run([sys.executable, "-c", code], env=env, cwd=PLUGIN, capture_output=True, text=True,
                          check=True).stdout


def test_the_tool_names_the_edge_port_it_is_given():
    assert "http://<name>.localhost:9123/" in _description("9123")
    assert "8767" not in _description("9123")


def test_the_tool_names_8767_by_default():
    assert "http://<name>.localhost:8767/" in _description(None)
