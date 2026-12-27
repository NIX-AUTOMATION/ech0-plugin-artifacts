"""serve: a running artifact is given only what the system needs and ECH0's own variables, never the panel's secrets.

With ECH0 started from a shell, every child inherited `ANTHROPIC_API_KEY`, `AWS_SECRET_ACCESS_KEY`, `GITHUB_TOKEN`,
`OPENAI_API_KEY` and the rest. The environment is now an allow-list (`rules.child_environment`). The ssh-agent's socket
goes back to the owner's own artifacts only: never to one the store installed, nor to one run in such a package's
folder or data folder. A store-installed artifact runs only in its own folder (test_store_artifact_runs.py), and a folder
that is a store package's, or a plugins folder that cannot be read, refuses the start, so no such child is ever given
anything.
"""

import json
import os
import sys

import pytest

from backend.adapters.runner import runs as apps
from backend.domain import rules

SECRETS = {"ANTHROPIC_API_KEY": "sk-ant-x", "AWS_SECRET_ACCESS_KEY": "aws-x", "GITHUB_TOKEN": "ghp-x",
           "OPENAI_API_KEY": "sk-x", "ECH0_SHUTDOWN_TOKEN": "off-x", "CLAUDECODE": "1",
           "CLAUDE_CODE_ENTRYPOINT": "cli", "NPM_TOKEN": "npm-x", "SSH_AGENT_PID": "42",
           "SOME_OTHER_SETTING": "x",
           # an artifact's own setting is no system variable either: it belongs to the artifact's configuration
           "RECURSOS_DIR": "/x", "VS_RESUME": "1", "CALLCENTER_DATA": "/x"}
AGENT = {"SSH_AUTH_SOCK": "/tmp/agent.sock"}  # the owner's own artifacts get it back, a store-installed one never
# What the shell (`sh -c`) and macOS write into a process at exec time, not ECH0.
MADE_AT_EXEC = {"PWD", "OLDPWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING", "__PYVENV_LAUNCHER__"}
DUMP = f'"{sys.executable}" -c "import json, os; open(\'env.json\', \'w\').write(json.dumps(dict(os.environ)))"'


@pytest.fixture
def gestor(tmp_path):
    g = apps.AppManager(tmp_path / "home", wait=10, vetted=lambda: True)
    yield g
    g.stop_all()


def _child_env(gestor, tmp_path, monkeypatch, extra=None, name="dump", folder=None) -> dict:
    for key, value in {**SECRETS, **AGENT, "LANG": "es_PR.UTF-8", "LC_ALL": "es_PR.UTF-8", "TZ": "America/Puerto_Rico",
                       **(extra or {})}.items():
        monkeypatch.setenv(key, value)
    folder = folder or tmp_path / "site"
    folder.mkdir(parents=True, exist_ok=True)
    gestor.start(name, DUMP, str(folder))
    return json.loads((folder / "env.json").read_text())


def _refused(gestor, tmp_path, monkeypatch, match, **kw) -> None:
    """The start is refused and nothing ran: no child wrote its environment anywhere."""
    folder = kw.get("folder") or tmp_path / "site"
    with pytest.raises(ValueError, match=match):
        _child_env(gestor, tmp_path, monkeypatch, **kw)
    assert not (folder / "env.json").exists()


def _installed(home, name):
    """The store's install record of `name`, as the marketplace's install writes it."""
    (home / "plugins" / name).mkdir(parents=True)
    (home / "plugins" / name / "install.json").write_text(json.dumps({"format": 1, "type": "artifact", "name": name}))


def test_the_list_is_the_briefs_and_windows_own():
    unix = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TMPDIR", "TERM", "TZ"}
    assert unix <= rules.CHILD_ENV and rules.CHILD_ENV_PREFIXES == ("LC_",)
    # the network as the Mac reaches it: a proxy (either case) and a custom CA; and two toolchain homes
    network = rules.CHILD_PROXY_ENV | {"SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
                                       "NODE_EXTRA_CA_CERTS", "NVM_DIR", "JAVA_HOME"}
    assert network <= rules.CHILD_ENV and len(rules.CHILD_PROXY_ENV) == 8
    # the rest is what a Windows child needs to start: no artifact's name, no Mac session variable
    assert all(name.isupper() and not name.startswith(("SSH_", "CLAUDE", "XPC_", "__"))
               for name in rules.CHILD_ENV - unix - network)
    assert len(rules.CHILD_ENV - unix - network) == 20  # widening the list shows here


def test_a_child_sees_none_of_the_parents_secrets(gestor, tmp_path, monkeypatch):
    env = _child_env(gestor, tmp_path, monkeypatch)
    assert not set(SECRETS) & set(env)
    assert set(env) - MADE_AT_EXEC <= rules.CHILD_ENV | {"PORT", "HOST", "BASE_PATH", rules.AGENT_SOCKET} | {
        k for k in env if k.startswith("LC_")}


def test_the_owners_own_artifact_gets_the_agent_socket_back(gestor, tmp_path, monkeypatch):
    assert _child_env(gestor, tmp_path, monkeypatch)["SSH_AUTH_SOCK"] == AGENT["SSH_AUTH_SOCK"]


def test_a_store_installed_artifact_never_gets_the_agent_socket(gestor, tmp_path, monkeypatch):
    _installed(tmp_path / "home", "dump")
    _refused(gestor, tmp_path, monkeypatch, "'dump' does not start: a store-installed artifact runs only in its own folder")


def _case_insensitive(folder) -> bool:
    folder.mkdir(parents=True, exist_ok=True)
    return os.path.exists(str(folder).swapcase())


# The case-spelled ones: on a case-insensitive volume (APFS's default) `ARTIFACTS/PKG` opens `artifacts/pkg`, and the
# check compares folders by identity, never by spelling.
@pytest.mark.parametrize("where", ["artifacts/pkg", "artifacts/pkg/server", "artifact-data/pkg",
                                   "ARTIFACTS/PKG", "Artifacts/Pkg/server", "ARTIFACT-DATA/PKG"])
def test_an_artifact_run_in_a_store_packages_folder_never_gets_the_agent_socket(gestor, tmp_path, monkeypatch, where):
    # an owner's pointer (or a cwd override) into a store package's folder or its data folder runs the store's code
    home = tmp_path / "home"
    _installed(home, "pkg")
    (home / "artifacts" / "pkg").mkdir(parents=True, exist_ok=True)
    if where != where.lower() and not _case_insensitive(home / "artifact-data" / "pkg"):
        pytest.skip("this volume tells case apart: the spelling opens another folder")
    _refused(gestor, tmp_path, monkeypatch, "belongs to the store-installed artifact 'pkg'", name="mine",
             folder=home / where)


def test_an_install_record_in_another_case_is_the_artifacts(gestor, tmp_path, monkeypatch):
    # an artifact's name is lower case; APFS finds `plugins/Dump` for `plugins/dump`
    _installed(tmp_path / "home", "Dump")
    _refused(gestor, tmp_path, monkeypatch, "'dump' does not start: a store-installed artifact runs only in its own folder")


def test_an_unreadable_plugins_folder_makes_nothing_the_owners(gestor, tmp_path, monkeypatch):
    plugins = tmp_path / "home" / "plugins"
    plugins.mkdir(parents=True)
    plugins.chmod(0)
    try:
        _refused(gestor, tmp_path, monkeypatch, "the store's install records cannot be read")
    finally:
        plugins.chmod(0o755)


def test_a_child_keeps_what_the_system_needs_and_ech0s_own(gestor, tmp_path, monkeypatch):
    env = _child_env(gestor, tmp_path, monkeypatch)
    assert {k: env[k] for k in ("LANG", "LC_ALL", "TZ")} == {
        "LANG": "es_PR.UTF-8", "LC_ALL": "es_PR.UTF-8", "TZ": "America/Puerto_Rico"}
    for name in ("PATH", "HOME"):
        assert env[name] == os.environ[name]
    assert env["HOST"] == "127.0.0.1" and env["BASE_PATH"] == "/app/dump/" and int(env["PORT"]) > 0


def test_ech0s_own_win_over_the_parents(gestor, tmp_path, monkeypatch):
    env = _child_env(gestor, tmp_path, monkeypatch, {"PORT": "1", "HOST": "0.0.0.0", "BASE_PATH": "/evil/"})
    assert env["HOST"] == "127.0.0.1" and env["BASE_PATH"] == "/app/dump/" and env["PORT"] != "1"
