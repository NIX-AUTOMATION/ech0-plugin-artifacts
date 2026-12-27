"""serve: a store-installed artifact that runs a command (a store artifact runs with the owner's own
access, the owner's decision of 4-dec-2026). It runs like the owner's own artifacts, in its own folder and with the same allow-listed environment (never
the ssh-agent's socket), but one the kill switch holds (the store revoked it, or its record cannot be trusted) never
starts, and with no kill switch connected nothing the store installed starts at all (`AppManager._store_check`)."""

import json
import shlex
import sys

import pytest

from backend.adapters.git import store as artifact_store
from backend.adapters.runner import runs as apps
from artifacts_tests.features.serve.test_child_environment import AGENT, DUMP, SECRETS, _installed

REVOKED = "habits 1.0.0 was revoked by the store (malware): it does not run"


def _gestor(home, refusal):
    asked: list[str] = []

    def store_refusal(name: str) -> str | None:
        asked.append(name)
        return refusal

    return apps.AppManager(home, wait=10, vetted=lambda: True, store_refusal=store_refusal), asked


def _own_folder(home, name="habits"):
    """A store package installed as one that runs: its manifest holds its run keys before its install record exists
    (the manager may not add them to a package the store installed as pages)."""
    root = home / "artifacts"
    root.mkdir(parents=True)
    artifact_store.create(root, name, name)
    manifest = json.loads((root / name / "artifact.json").read_text())
    artifact_store.write(root, name, [{"path": "artifact.json", "content": json.dumps(
        {**manifest, "start": shlex.split(DUMP)})}], "how it runs", allow_run_keys=True)
    _installed(home, name)
    return root / name


@pytest.fixture
def environ(monkeypatch):
    for key, value in {**SECRETS, **AGENT}.items():
        monkeypatch.setenv(key, value)


def test_a_store_artifact_the_kill_switch_lets_through_runs_like_the_owners_own(tmp_path, environ):
    home = tmp_path / "home"
    folder = _own_folder(home)
    gestor, asked = _gestor(home, None)
    try:
        gestor.start("habits", DUMP, str(folder))
        env = json.loads((folder / "env.json").read_text())
    finally:
        gestor.stop_all()
    assert asked == ["habits"]
    assert not set(SECRETS) & set(env) and "SSH_AUTH_SOCK" not in env  # the owner's agent socket stays the owner's


def test_a_revoked_store_artifact_never_starts(tmp_path, environ):
    home = tmp_path / "home"
    folder = _own_folder(home)
    gestor, asked = _gestor(home, REVOKED)
    try:
        with pytest.raises(ValueError, match="'habits' does not start: habits 1.0.0 was revoked by the store"):
            gestor.start("habits", DUMP, str(folder))
    finally:
        gestor.stop_all()
    assert asked == ["habits"] and not (folder / "env.json").exists()


def test_with_no_kill_switch_connected_nothing_the_store_installed_starts(tmp_path, environ):
    home = tmp_path / "home"
    folder = _own_folder(home)
    gestor = apps.AppManager(home, wait=10, vetted=lambda: True)
    try:
        with pytest.raises(ValueError, match="no kill switch is connected for what the store installed"):
            gestor.start("habits", DUMP, str(folder))
    finally:
        gestor.stop_all()
    assert not (folder / "env.json").exists()


def test_the_owners_own_artifact_never_asks_the_kill_switch(tmp_path, environ):
    home = tmp_path / "home"
    folder = tmp_path / "site"
    folder.mkdir()
    gestor, asked = _gestor(home, REVOKED)
    try:
        gestor.start("mine", DUMP, str(folder))
    finally:
        gestor.stop_all()
    assert asked == [] and (folder / "env.json").exists()


def test_the_kill_switch_stops_a_running_store_artifact_and_it_does_not_start_again(tmp_path, environ):
    home = tmp_path / "home"
    folder = _own_folder(home)
    answer: list = [None]
    gestor = apps.AppManager(home, wait=10, vetted=lambda: True, store_refusal=lambda name: answer[0])
    own = tmp_path / "site"
    own.mkdir()
    try:
        sleeper = f'"{sys.executable}" -c "import time; time.sleep(60)"'
        gestor.start("mine", sleeper, str(own))
        gestor.start("habits", DUMP.replace("dict(os.environ)))", "dict(os.environ))); import time; time.sleep(60)"),
                     str(folder))
        assert gestor.alive("habits") is True and gestor.stop_refused() == []
        answer[0] = REVOKED  # the store's list now names it
        assert gestor.stop_refused() == ["habits"]
        assert gestor.alive("habits") is None and gestor.alive("mine") is True  # the owner's own runs on
        with pytest.raises(ValueError, match="revoked by the store"):
            gestor.start("habits")
    finally:
        gestor.stop_all()
