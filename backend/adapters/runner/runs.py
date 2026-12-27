"""The live apps: web servers the agent starts and the Canvas shows.

An artifact is a still file; an app is a process listening on a port (Vite,
Next, Streamlit, Flask, `python -m http.server`…). The panel runs them, since it
is the process that lives all the time: so an app stays up even while the MCP
server goes off and on.

ECH0 starts an app by itself only by its power mode (rule change 1, S-029;
power.py): `always` at the panel's launch and after a crash, `on_demand`
when it is opened. A mode starts anything only once the owner set it from
the panel (`set_mode`, then power.Approvals) and only while the manifest's
run keys are still the ones approved (`run_keys_digest`); `auto_start` is
the one door, and `stop` holds an app until the owner or the agent starts
it again. Otherwise only the user (panel) or the agent on the user's
request (the `serve` tool) turns one on or off; an app that is off answers
ECH0's offline page (bridge.py).

Each app lives at the path `/app/<name>/` (on this Mac and, if the user
publishes it, at its public address) and the proxy (proxy.py) serves it there.
That is why the name IS the path: the app is set up with that base when it
starts (`BASE_PATH`), and renaming it means starting it again.

An app is a folder artifact with a history (`.git`) whose manifest
(`artifact.json`, artifact_store.py) says how it starts: `start` (the
command), `cwd` (a path inside the folder, or an absolute path for a
pointer that runs an app kept elsewhere), `port` and `strip_prefix`.
There is no other registry: `start` writes those keys with one commit,
`remove` drops them and the folder stays. Those run keys are trusted only
once the artifacts migration has vetted them (`vetted`,
artifact_migration.run_keys_vetted: every run key no app vouched for is
stripped, and the agent can write none); until then no app is listed and
none starts. A new app never inherits the public or private state of a
deleted artifact of its name (`forget`). Whether an app is public is not
here: that choice lives in visibility.json (publishing.py), one per
artifact, and only the user makes it, from the panel.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
import unicodedata
from pathlib import Path

from ..git import store as artifact_store
from ...domain.rules import POWER_KEYS, child_environment, power_refusal, run_keys_digest
from ech0_plugin.platform import processes
from ech0_plugin.platform.processes import is_listening
from ...adapters.runner.process import free_port as _free_port, spawn, wait_listening
from ech0_plugin.platform.paths import save_registry

APP_NAME = artifact_store.NOMBRE
ACTIONS = ("start", "stop", "restart", "remove", "list", "logs")
# What is read of a log at once: enough to see a traceback.
LOG_LINES_MAX = 400
# How long a freshly started app is waited on to open its port.
START_WAIT_S = 20.0
# The manifest keys that make a folder artifact an app.
APP_KEYS = ("start", "port", "cwd", "mode", "strip_prefix")
START_MESSAGE = "Record how it starts"
MODE_MESSAGE = "Set its power mode"
REMOVE_MESSAGE = "Stop being an app"
HISTORY_MESSAGE = "Start its history"
NOT_VETTED = ("no app runs until the artifacts migration has vetted the run keys "
              "(it runs at the panel's start): try again after it")


def path_of(name: str) -> str:
    return f"/app/{name}/"


def review_folder(entry, root: Path, name) -> Path | None:
    """The folder the ECH0 review reads for `name`: the app's cwd when it
    lies outside `root/<name>` (a pointer: the folder it serves, never its
    bare manifest), else the folder artifact, else None. `entry` is
    `AppManager.registered(name)` or None."""
    cwd = entry.get("cwd") if isinstance(entry, dict) else None
    if isinstance(name, str) and isinstance(cwd, str) and cwd:
        path = Path(cwd)
        own = Path(root) / name
        if path != own and own not in path.parents and path.is_dir():
            return path
    if artifact_store.is_folder(root, name):
        return Path(root) / name
    return None


def _identity(path) -> tuple[int, int] | None:
    """The folder `path` opens, as (device, inode), or None when it cannot be read: two spellings of one folder (case,
    Unicode normalisation, links) have one identity."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def _kill(process: subprocess.Popen, grace: float = 5.0) -> None:
    """The process and all its children: `npm run dev` is a shell, npm and node.

    The tunnel and the MCP server want the same, so it lives once in
    processes.py (its own group and `killpg` on Unix, `taskkill /T` on Windows).
    """
    processes.kill_tree(process, grace)


def _folded(path: str) -> str:
    """`path` as APFS compares names by default, ignoring case and Unicode normalization: `os.path.realpath` keeps the
    case it is given, so `<home>/Artifacts/PKG` would not otherwise be `<home>/artifacts/pkg`. On a case-sensitive volume
    this only makes more folders a store package's, never fewer."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", path).casefold())


def _named_in(name: str, installed: set[str]) -> bool:
    """Whether `name` is one of `installed` as APFS compares names (`_folded`): `PKG` is the store's `pkg`."""
    return _folded(name) in {_folded(other) for other in installed}


class AppManager:
    """This installation's apps. Thread safe: the panel serves each request in
    its own thread and the proxy asks from another."""

    def __init__(self, root: Path, wait: float = START_WAIT_S, artifacts_root: Path | None = None,
                 owner=lambda: None, vetted=None, forget=lambda name: True, store_refusal=None) -> None:
        # Why a store-installed artifact may not start now (the kill switch's list, a record that cannot be trusted:
        # the plugins context's, which app/ connects; artifacts imports nothing of plugins), or None: it then runs
        # like the owner's own. With none, nothing the store installed starts at all.
        self.store_refusal = store_refusal
        # The account's slug now, or None: it caps the name of an artifact
        # a registration creates (artifact_store.flat_cap).
        self.owner = owner
        # Whether the manifests' run keys may be trusted: by default the
        # migration's record says so (fail closed). Tests pass their own.
        if vetted is None:
            from ..migration import run_keys_vetted

            def vetted():
                return run_keys_vetted(root)
        self.vetted = vetted
        # Forget the visibility entry of `name` before a new folder artifact
        # takes it (the panel's VISIBILITY.drop); False when it cannot.
        self.forget = forget
        # Where the apps live: every folder artifact whose manifest has a
        # `start`. An app started with no cwd is born here.
        self.artifacts_root = Path(artifacts_root) if artifacts_root is not None else Path(root) / "artifacts"
        # ECH0's home: where the store's install records are (`_owners_own`).
        self._home = Path(root)
        self.logs_dir = Path(root) / "apps-logs"
        self.wait = wait
        self._processes: dict[str, subprocess.Popen] = {}
        # Apps the owner or the agent stopped: no automatic start reaches
        # them until one starts them again (`start`) or sets a mode.
        self._held: set[str] = set()
        # Set by `stop_all`: the panel is closing, nothing starts by itself.
        self._closing = False
        self._lock = threading.RLock()

    # ── the manifests ──────────────────────────────────────────────────────
    def _manifest(self, name) -> dict | None:
        """The valid manifest of the folder artifact `name` with its
        `.git`, read afresh, or None. Its run keys are not trusted here."""
        if not isinstance(name, str) or not APP_NAME.match(name):
            return None
        if not artifact_store.is_folder(self.artifacts_root, name):
            return None
        folder = self.artifacts_root / name
        if not (folder / ".git").is_dir():
            return None
        manifest, _error = artifact_store.read_manifest(folder)
        return manifest

    def _entry(self, name: str, manifest: dict) -> dict:
        """How an app starts, from one read of its manifest (it has `start`)."""
        folder = self.artifacts_root / name
        cwd = manifest.get("cwd")
        return {
            "command": artifact_store.command_of(manifest["start"]),
            "cwd": str(folder if cwd is None else Path(cwd) if os.path.isabs(cwd) else folder / cwd),
            "port": manifest.get("port"),
            "strip_prefix": manifest.get("strip_prefix") is True,
            "mode": manifest.get("mode"),
        }

    def _entry_of(self, name) -> dict | None:
        """How the app `name` starts, read afresh from its manifest:
        {command, cwd (absolute), port, strip_prefix, mode}, or None (the
        run keys are not vetted yet, no folder artifact of that name, one
        with no `.git`, an invalid manifest, or no `start`)."""
        if not isinstance(name, str) or not APP_NAME.match(name) or not self.vetted():
            return None
        manifest = self._manifest(name)
        if manifest is None or "start" not in manifest:
            return None
        return self._entry(name, manifest)

    def _read(self) -> dict[str, dict]:
        """Every app: {name: its entry}, from the manifests."""
        root = self.artifacts_root
        names = sorted(p.name for p in root.iterdir()) if root.is_dir() else []
        entries = {n: self._entry_of(n) for n in names}
        return {n: e for n, e in entries.items() if e is not None}

    def _record(self, name: str, command: str, app_folder: Path, port: int, strip_prefix: bool) -> None:
        """Write how `name` starts into its manifest (one commit, none when
        nothing changed). `cwd` is relative inside the folder, absent for
        the folder itself, absolute elsewhere; `strip_prefix` only when true.
        A folder artifact of that name must exist; for a folder elsewhere
        with none, a pointer is made (artifact_store.create_bare). A folder
        artifact with no `.git` first gets its history
        (artifact_store.start_history, which refuses what an import
        refuses)."""
        folder = self.artifacts_root / name
        additions = {"start": artifact_store.start_from_command(command), "port": port}
        real = Path(os.path.abspath(app_folder))
        if real != folder:
            additions["cwd"] = (real.relative_to(folder).as_posix() if folder in real.parents
                                and artifact_store.path_error(real.relative_to(folder).as_posix()) is None
                                else str(real))
        if strip_prefix:
            additions["strip_prefix"] = True
        if not artifact_store.is_folder(self.artifacts_root, name):
            artifact_store.create_bare(self.artifacts_root, name, {"name": name, "title": name, **additions},
                                       START_MESSAGE, owner=self.owner(), allow_run_keys=True)
            return
        manifest, error = artifact_store.read_manifest(folder)
        if manifest is None:
            raise ValueError(f"the artifact.json of '{name}' is not valid: {error}")
        if not os.path.lexists(folder / ".git"):
            artifact_store.start_history(self.artifacts_root, name, HISTORY_MESSAGE)
        wanted = {k: v for k, v in manifest.items() if k not in APP_KEYS}
        wanted.update(additions)
        # Its power mode stays (only `set_mode` changes it); a new command
        # no longer matches the owner's approval of it (power.py).
        if "mode" in manifest:
            wanted["mode"] = manifest["mode"]
        artifact_store.write(self.artifacts_root, name,
                             [{"path": artifact_store.MANIFEST, "content": artifact_store.manifest_text(wanted)}],
                             START_MESSAGE, allow_run_keys=True)

    @staticmethod
    def _valid_name(name) -> str:
        if not isinstance(name, str) or not APP_NAME.match(name):
            raise ValueError("el nombre de la app: minúsculas, números y guiones, hasta 40")
        return name

    def _require_entry(self, name: str) -> dict:
        entry = self._entry_of(self._valid_name(name))
        if entry is None:
            raise ValueError(f"no existe la app '{name}'")
        return entry

    # ── the state ──────────────────────────────────────────────────────────
    def _running_process(self, name: str) -> subprocess.Popen | None:
        process = self._processes.get(name)
        return process if process is not None and process.poll() is None else None

    def current_state(self, name: str) -> dict:
        with self._lock:
            entry = self._require_entry(name)
            process = self._processes.get(name)
            alive = process is not None and process.poll() is None
            state = {
                "name": name,
                "path": path_of(name),
                "command": entry.get("command", ""),
                "cwd": entry.get("cwd", ""),
                "port": entry.get("port"),
                "strip_prefix": bool(entry.get("strip_prefix")),
                "mode": entry.get("mode"),
                "running": alive,
                "listening": bool(alive and entry.get("port") and self._answers(name, entry["port"])),
            }
            if process is not None and not alive:
                state["exit_code"] = process.returncode
            return state

    def list_apps(self) -> list[dict]:
        with self._lock:
            return [self.current_state(n) for n in sorted(self._read())]

    def target(self, name: str) -> tuple[int, bool, bool] | None:
        """(port, strip_prefix, False) of an app that is running, or None.
        What the proxy asks on every request. The third item is
        always False: the bridge decides the web by visibility.json
        (publishing.py), never by the app."""
        with self._lock:
            if not isinstance(name, str) or not APP_NAME.match(name) or self._running_process(name) is None:
                return None
            entry = self._entry_of(name)
            if not entry or not entry.get("port"):
                return None
            return int(entry["port"]), bool(entry.get("strip_prefix")), False

    def _answers(self, name: str, port) -> bool:
        """Whether `name` answers now, on its TCP port."""
        return bool(port) and is_listening(port)

    def registered(self, name: str) -> dict | None:
        """How `name` starts, read afresh from its manifest, or None (the
        bridge's question: is this an app that is off, or no app at all?)."""
        with self._lock:
            return self._entry_of(name)

    # ── what the agent asks for ──────────────────────────────────────────────
    def start(self, name: str, command: str | None = None, cwd: str | None = None,
              port: int | None = None, strip_prefix: bool | None = None) -> dict:
        """Start (or start again) an app. With no `command`, the one that was
        there with what it had. How it starts goes into its manifest
        (`_record`).

        A new app with no cwd runs in the folder artifact named after it
        (`artifacts_root/<name>`): an existing one is reused, else it is
        created from the ECH0 template, after every other check. A new app
        with a cwd outside its folder artifact gets a pointer of its name
        when it has none. A name that is not an artifact name, or a plain
        folder of that name in the way, is refused (ValueError) and nothing
        is written.

        With no command, no cwd and no earlier entry, a folder artifact of
        that name starts with the command its content implies (its files
        only, never its manifest's `start`): "turn it on" by name.

        Refused (ValueError, nothing written) while the run keys are not
        vetted (NOT_VETTED), and for a new artifact's name whose visibility
        entry cannot be forgotten (`forget`)."""
        self._valid_name(name)
        with self._lock:
            if not self.vetted():
                raise ValueError(NOT_VETTED)
            previous = self._entry_of(name) or {}
            if command is None and cwd is None and not previous:
                command = self._start_of(name)
            command = command if command is not None else previous.get("command")
            if not isinstance(command, str) or not command.strip():
                raise ValueError("falta `command`: el comando que arranca la app")
            new_artifact = False
            if cwd is None and not previous.get("cwd"):
                # artifact_store.create refuses a name that is no slug and
                # anything already at that path, before writing a byte.
                app_folder = self.artifacts_root / name
                new_artifact = not artifact_store.is_folder(self.artifacts_root, name)
            else:
                cwd = cwd if cwd is not None else previous.get("cwd")
                app_folder = Path(os.path.expanduser(str(cwd)))
                if not app_folder.is_dir():
                    raise ValueError(f"no existe la carpeta {app_folder}")
                if not artifact_store.is_folder(self.artifacts_root, name):
                    error = artifact_store.slug_error(name, self.owner())
                    if error:
                        raise ValueError(error)
                    if os.path.lexists(self.artifacts_root / name):
                        raise ValueError(f"'{name}' already exists and is no folder artifact")
            if port is None:
                port = previous.get("port") if command == previous.get("command") else None
            if port is not None:
                if artifact_store.port_error(port):
                    raise ValueError("`port` tiene que ser un número entre 1024 y 65535")
                # A port another process holds: it is said, rather than blindly
                # starting an app that will not be able to listen.
                if self._running_process(name) is None and is_listening(port):
                    raise ValueError(f"el puerto {port} ya lo usa otro proceso")
            if strip_prefix is None:
                strip_prefix = bool(previous.get("strip_prefix"))
            if not artifact_store.is_folder(self.artifacts_root, name) and not self.forget(name):
                # A new folder artifact (from the template, or a pointer)
                # would inherit a deleted one's public or private state.
                raise ValueError(f"visibility.json cannot be read: '{name}' is not created")
            if new_artifact:
                artifact_store.create(self.artifacts_root, name, name, owner=self.owner())
            old = self._processes.pop(name, None)
            if old is not None:
                _kill(old)
            if port is None:
                port = _free_port()
            self._record(name, command, app_folder, port, bool(strip_prefix))
            entry = self._entry_of(name)
            self._held.discard(name)
            self._start_process(name, entry)
        self._wait_listening(name, port)
        return self.current_state(name)

    def _start_of(self, name: str) -> str | None:
        """The shell command a folder artifact's files imply, or None. Never
        its manifest's `start`: one nobody vetted would run."""
        if not artifact_store.is_folder(self.artifacts_root, name):
            return None
        start = artifact_store.deduce_runtime(self.artifacts_root / name, None)["start"]
        return shlex.join(start) if isinstance(start, list) else None

    def _installed_names(self) -> set[str] | None:
        """The names with an install record (`<home>/plugins/<name>/install.json`, which the marketplace's install
        writes and no edit of the artifact can remove), or None when the plugins folder cannot be read."""
        plugins = self._home / "plugins"
        try:
            return {p.name for p in plugins.iterdir() if os.path.lexists(p / "install.json")} \
                if os.path.lexists(plugins) else set()
        except OSError:
            return None

    def store_installed(self, name: str) -> bool:
        """Whether the store installed `name` (an install record of its name), or the records cannot be read: its
        pages are then a store package's (the bridge's package CSP, no preview on the panel's host)."""
        installed = self._installed_names()
        return installed is None or _named_in(name, installed)

    def _store_package_at(self, cwd: str, installed: set[str]) -> str | None:
        """The store-installed artifact whose folder (`artifacts/<name>`) or data folder (`artifact-data/<name>`) is,
        or holds, `cwd`, or None. Folders are compared by identity (`_identity`: device and inode), never by spelling:
        on a case-insensitive volume `ARTIFACTS/PKG` opens `artifacts/pkg`, and realpath keeps the case it was given."""
        targets: dict[tuple[int, int], str] = {}
        for name in sorted(installed):
            for folder in (self.artifacts_root / name, self._home / "artifact-data" / name):
                ident = _identity(folder)
                if ident is not None:
                    targets.setdefault(ident, name)
        if not targets:
            return None
        real = Path(os.path.realpath(cwd))
        for folder in (real, *real.parents):
            name = targets.get(_identity(folder))
            if name is not None:
                return name
        return None

    def _owners_own(self, name: str, cwd: str) -> bool:
        """Whether `name`, run in `cwd`, is the owner's own artifact and not one the store installed: no install
        record of its name, and a folder (by identity) that is not, and is not inside, a store-installed artifact's
        folder or its data folder. A plugins folder that cannot be read makes nothing the owner's."""
        installed = self._installed_names()
        if installed is None or _named_in(name, installed):
            return False
        return self._store_package_at(cwd, installed) is None

    def _cwd_refusal(self, name: str, cwd: str, command: str = "") -> str | None:
        """Why `name` may not run in `cwd`, or None. What is the store's is decided by the folder that runs, not only
        by the name: a `cwd` (a pointer artifact's, or one given to `start`) whose real path is, or sits inside, a store
        package's folder or data folder is refused unless it is that package's own folder; a store package runs only
        in its own folder. An owner's artifact whose `command` names, as a word, a file or folder inside a store
        package's folders is refused too: it would run the store's code past the kill switch (`_store_word`)."""
        installed = self._installed_names()
        if installed is None:
            return "the store's install records cannot be read"
        target = self._store_package_at(cwd, installed)
        if _named_in(name, installed):
            own = _identity(self.artifacts_root / name)
            if own is None or _identity(cwd) != own:
                return f"a store-installed artifact runs only in its own folder, not in {cwd}"
            return None
        if target is not None:
            return f"its folder {cwd} belongs to the store-installed artifact '{target}'"
        return self._store_word(cwd, command, installed)

    def _store_word(self, cwd: str, command: str, installed: set[str]) -> str | None:
        """Why `command` (run in `cwd`) names a path inside a store package's folder or data folder, or None. Each word,
        and what follows the `=` of an option, is looked at as the shell would open it (`~` expanded, relative to
        `cwd`); folders are compared by identity (`_store_package_at`). A script that reaches the store's files some
        other way is not seen here."""
        try:
            words = shlex.split(command)
        except ValueError:
            words = command.split()
        for word in words:
            for candidate in {word, word.partition("=")[2]} - {""}:
                path = os.path.join(cwd, os.path.expanduser(candidate))
                if not os.path.lexists(path):
                    continue
                target = self._store_package_at(path, installed)
                if target is not None:
                    return f"its command names {candidate}, inside the store-installed artifact '{target}'"
        return None

    def _start_process(self, name: str, entry: dict) -> None:
        refusal = self._cwd_refusal(name, entry["cwd"], entry.get("command", ""))
        if refusal:
            raise ValueError(f"'{name}' does not start: {refusal}")
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        # Only what the system needs and ECH0's own: none of the panel's secrets (rules.child_environment). Every
        # launch is an approved one (`start`, by the owner or the agent at the owner's request; `auto_start`, by the
        # owner's approval of the run keys), so the ssh-agent's socket goes to the owner's own artifacts, never to one
        # the store installed.
        env = child_environment(os.environ, {
            "PORT": str(entry["port"]), "HOST": "127.0.0.1",
            "BASE_PATH": "/" if entry.get("strip_prefix") else path_of(name),
        }, agent_socket=self._owners_own(name, entry["cwd"]))
        self._store_check(name)
        self._processes[name] = spawn(entry["command"], entry["cwd"], self.logs_dir / f"{name}.log", env)

    def _store_check(self, name: str) -> None:
        """A store-installed artifact starts like the owner's own, unless the kill switch holds it or its install
        record cannot be trusted: then a ValueError the caller says, and nothing runs. With no check connected, nothing
        the store installed starts."""
        installed = self._installed_names()
        if installed is not None and not _named_in(name, installed):
            return
        refusal = (self.store_refusal(name) if self.store_refusal is not None else
                   "no kill switch is connected for what the store installed")
        if refusal:
            raise ValueError(f"'{name}' does not start: {refusal}")

    def stop_refused(self) -> list[str]:
        """The kill switch's look at what runs: each running store-installed artifact `store_refusal` now refuses (the
        store revoked it, its record cannot be trusted; with no check connected, every one) is stopped and held, so it
        does not start again by itself. The names it stopped. The owner's own artifacts are never looked at."""
        installed = self._installed_names() or set()
        stopped = []
        for name in [n for n in list(self._processes) if _named_in(n, installed) and self.alive(n) is True]:
            refusal = (self.store_refusal(name) if self.store_refusal is not None else
                       "no kill switch is connected for what the store installed")
            if refusal:
                self.stop(name)
                stopped.append(name)
        return stopped

    def _wait_listening(self, name: str, port: int) -> None:
        wait_listening(port, self.wait, lambda: self._processes.get(name), lambda p: self._answers(name, p))

    def stop(self, name: str) -> dict:
        """Stop it and hold it: no automatic start reaches it (power.py)
        until `start`, or until the owner sets its power mode again."""
        with self._lock:
            self._require_entry(name)
            self._held.add(name)
            process = self._processes.pop(name, None)
            if process is not None:
                _kill(process)
        return self.current_state(name)

    def restart(self, name: str) -> dict:
        with self._lock:
            self._require_entry(name)
        return self.start(name)

    def remove(self, name: str) -> None:
        """Stop it and drop how it starts (APP_KEYS) from its manifest, one
        commit; the folder artifact stays. Refused (ValueError) while the
        run keys are not vetted, and for a name that is no app (a folder
        artifact with no `.git` included)."""
        with self._lock:
            if not self.vetted():
                raise ValueError(NOT_VETTED)
            self._require_entry(name)
            self._held.discard(name)
            process = self._processes.pop(name, None)
            if process is not None:
                _kill(process)
            manifest, error = artifact_store.read_manifest(self.artifacts_root / name)
            if manifest is None:
                raise ValueError(f"the artifact.json of '{name}' is not valid: {error}")
            kept = {k: v for k, v in manifest.items() if k not in APP_KEYS}
            artifact_store.write(self.artifacts_root, name,
                                 [{"path": artifact_store.MANIFEST, "content": artifact_store.manifest_text(kept)}],
                                 REMOVE_MESSAGE, allow_run_keys=True)
            try:
                (self.logs_dir / f"{name}.log").unlink()
            except OSError:
                pass

    def logs(self, name: str, lines: int = 100) -> str:
        self._require_entry(name)
        lines = max(1, min(int(lines), LOG_LINES_MAX))
        try:
            text = (self.logs_dir / f"{name}.log").read_text(errors="replace")
        except OSError:
            return ""
        return "\n".join(text.splitlines()[-lines:])

    # ── the power modes (power.py) ─────────────────────────────────────────
    def set_mode(self, name: str, mode: str | None) -> str:
        """Write `mode` (artifact_store.MODES, or None for manual) into the
        app's manifest with one commit (none when nothing changed), and give
        the run keys' digest as written, for the owner's approval. With no
        port it also records a free one in that commit. Setting a mode lets
        go of a stop's hold. The privileged write (`allow_run_keys`): only
        the panel's owner route calls this. Refused (ValueError) for a mode
        out of MODES, while the run keys are not vetted, and for no app."""
        if mode is not None and mode not in artifact_store.MODES:
            raise ValueError("mode must be always, on_demand or manual")
        with self._lock:
            if not self.vetted():
                raise ValueError(NOT_VETTED)
            self._require_entry(name)
            manifest, error = artifact_store.read_manifest(self.artifacts_root / name)
            if manifest is None:
                raise ValueError(f"the artifact.json of '{name}' is not valid: {error}")
            wanted = {k: v for k, v in manifest.items() if k != "mode"}
            if mode is not None:
                wanted["mode"] = mode
                if "port" not in wanted:
                    wanted["port"] = _free_port()
                self._held.discard(name)
            artifact_store.write(self.artifacts_root, name,
                                 [{"path": artifact_store.MANIFEST, "content": artifact_store.manifest_text(wanted)}],
                                 MODE_MESSAGE, allow_run_keys=True)
            return run_keys_digest(name, wanted)

    def _power_refusal(self, name, manifest, approved) -> str | None:
        """Why the power mode of `name` (its manifest, already read) may
        not start it, or None: the run keys not vetted, no app, no explicit
        `start` (a start deduced from its files never qualifies,
        ech0#101), no mode, or run keys that are not the approved ones
        (`approved`, the digest power.Approvals holds, or None)."""
        return power_refusal(self.vetted(), name, manifest, approved)

    def approved_mode(self, name, approved) -> str | None:
        """The power mode that may start `name` now (`_power_refusal`
        passes), or None: manual."""
        with self._lock:
            manifest = self._manifest(name)
            if self._power_refusal(name, manifest, approved) is not None:
                return None
            return manifest["mode"]

    def modes(self, approved: dict) -> dict[str, str]:
        """{name: power mode} of every app whose mode may start it, by the
        approvals in `approved` ({name: digest})."""
        root = self.artifacts_root
        names = sorted(p.name for p in root.iterdir()) if root.is_dir() else []
        found = {n: self.approved_mode(n, approved.get(n)) for n in names}
        return {n: mode for n, mode in found.items() if mode is not None}

    def auto_start(self, name: str, approved, allowed=lambda: True) -> str:
        """The one automatic start (power.py): under the lock, one read of
        the manifest, checked (`_power_refusal`), then that same read
        launched, never waited on. "started", or why not: the refusals of
        `_power_refusal`, "running", "closing" (`stop_all` ran), "held"
        (stopped by the owner or the agent), "no port", "port busy",
        "blocked" (`allowed()` False: the plan is blocked)."""
        with self._lock:
            manifest = self._manifest(name)
            refusal = self._power_refusal(name, manifest, approved)
            if refusal is not None:
                return refusal
            if self._running_process(name) is not None:
                return "running"
            if self._closing:
                return "closing"
            if name in self._held:
                return "held"
            entry = self._entry(name, manifest)
            if not entry["port"]:
                return "no port"
            if is_listening(entry["port"]):
                return "port busy"
            if not allowed():
                return "blocked"
            self._start_process(name, entry)
            return "started"

    def held(self, name) -> bool:
        with self._lock:
            return name in self._held

    def alive(self, name) -> bool | None:
        """True while its process runs, False when the process it was given
        ended by itself (a crash, or an exit), None when it has none (never
        started, or stopped)."""
        with self._lock:
            process = self._processes.get(name)
            return None if process is None else process.poll() is None

    def listening(self, name) -> bool:
        """Whether it answers now, on its declared port."""
        entry = self.registered(name)
        return bool(entry and entry.get("port") and self._answers(name, entry["port"]))

    def idle_stop(self, name) -> None:
        """Stop it for being idle (power.py): unlike `stop`, it is not held,
        so the next open starts it again."""
        with self._lock:
            process = self._processes.pop(name, None)
        if process is not None:
            _kill(process)

    # ── the panel's life cycle ─────────────────────────────────────────
    def stop_all(self) -> None:
        """Stop every app as the panel closes; from then on no power mode
        starts one (`auto_start` answers "closing")."""
        with self._lock:
            self._closing = True
            for name in list(self._processes):
                process = self._processes.pop(name)
                try:
                    _kill(process, grace=3.0)
                except Exception:  # boundary: process — the app's process; shutting down: the others go on
                    pass
