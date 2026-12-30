"""In-memory fakes of artifacts' ports, for the use cases' unit tests (features/*/test_*_unit.py; taken from 0.35.0's
contexts/artifacts). Each has a contract test (adapters/test_contracts.py) that runs the same cases against the fake and
the real adapter, so a fake cannot drift from what the adapter does."""

from __future__ import annotations

from pathlib import PurePath

from backend.domain import rules
from backend.domain.model import Artifact, Located, NewArtifact, Sha, Version


class FakeArtifactRepository:
    """The artifacts folder as a dict: folder artifacts (a title and a history of commits, newest first) and loose files
    (a name and its bytes), with the rules the real repository has (names, a no-change write, the order of a listing)."""

    def __init__(self) -> None:
        self.folders: dict[str, dict] = {}
        self.loose: dict[str, bytes] = {}
        self.order: list[str] = []  # most recent first, whatever kind
        self._commits = 0

    def _sha(self) -> Sha:
        self._commits += 1
        return Sha(f"{self._commits:040x}")

    def _folder(self, slug: object) -> dict:
        if not isinstance(slug, str) or slug not in self.folders:
            raise ValueError(f"there is no folder artifact called {slug!r}")
        return self.folders[slug]

    def list_all(self, folder: PurePath) -> list[Artifact]:
        return [Artifact(name, "folder" if name in self.folders else "file", 0, 0, True,
                         self.folders[name]["title"] if name in self.folders else None, None, None, {})
                for name in self.order]

    def create(self, root: PurePath, slug: object, title: object, owner: str | None = None,
               lang: str = "es", page: str | None = None, graphite=None) -> NewArtifact:
        error = rules.slug_error(slug)
        if error:
            raise ValueError(error)
        if slug in self.folders:
            raise ValueError(f"'{slug}' already exists")
        sha = self._sha()
        message = f"Create {slug} from the ECH0 template" if page is None else f"Create {slug}"
        self.folders[slug] = {"title": title, "lang": lang, "files": {"index.html": page or ""}, "history": [Version(sha, message, 0)]}
        self.order.insert(0, slug)
        return NewArtifact(slug, title, sha)

    def write_one(self, root: PurePath, slug: object, path: str, content: str, message: str) -> Sha:
        folder = self._folder(slug)
        folder["files"][path] = content
        sha = self._sha()
        folder["history"].insert(0, Version(sha, message, 0))
        return sha

    def write(self, root: PurePath, slug: object, files: object, message: object) -> Sha | None:
        folder = self._folder(slug)
        if not isinstance(files, list) or not 1 <= len(files) <= 50:
            raise ValueError("files must be a list of 1 to 50 items")
        wanted = {item["path"]: item["content"] for item in files}
        if all(folder["files"].get(path) == content for path, content in wanted.items()):
            return None
        folder["files"].update(wanted)
        sha = self._sha()
        folder["history"].insert(0, Version(sha, message, 0))
        return sha

    def history(self, root: PurePath, slug: object, limit: object = 20) -> list[Version]:
        return list(self._folder(slug)["history"][:limit])

    def is_folder(self, root: PurePath, slug: object) -> bool:
        return isinstance(slug, str) and slug in self.folders

    def has_entry_page(self, root: PurePath, slug: object) -> bool:
        return self.is_folder(root, slug) and "index.html" in self.folders[slug]["files"]

    def has_viewer_file(self, root: PurePath, slug: object) -> bool:
        return False

    def entry_file(self, root: PurePath, slug: object) -> PurePath | None:
        return PurePath(root) / slug / "index.html" if self.has_entry_page(root, slug) else None

    def locate(self, folder: PurePath, name: str) -> Located | None:
        if name in self.folders:
            return Located("folder", name)
        return Located("file", name) if name in self.loose else None

    def remove(self, folder: PurePath, located: Located) -> bool:
        return self.delete_named(folder, located.name)

    def delete_named(self, folder: PurePath, name: str) -> bool:
        if name in self.folders:
            del self.folders[name]
        elif name in self.loose:
            del self.loose[name]
        else:
            return False
        self.order.remove(name)
        return True

    def add_loose(self, name: str, data: bytes = b"") -> None:
        """A file somebody left in the folder (the real one is written beside the artifacts)."""
        self.loose[name] = data
        self.order.insert(0, name)


class FakeCanvasFile:
    """`canvas.json` as a dict of what was asked, by path."""

    def __init__(self) -> None:
        self.asked: dict[str, str] = {}

    def pedir_mostrar(self, path: PurePath, nombre: str) -> None:
        self.asked[str(path)] = nombre

    def leer_mostrar(self, path: PurePath) -> dict:
        return {"show": self.asked[str(path)], "at": 1.0} if str(path) in self.asked else {}


class FakeLooseFiles:
    """The loose files preview and show ask: which file a name is, and whether its real path stays in the folder
    (`outside` are the names that are links out of it). Held to the real adapter by adapters/test_contracts.py."""

    def __init__(self, files=(), outside=(), into=None) -> None:
        # `into`: the loose names that are links into a folder of the artifacts folder, and that folder's name.
        self.files, self.outside, self.into = set(files), set(outside), dict(into or {})

    def resolver(self, carpeta: PurePath, nombre: str) -> PurePath | None:
        return carpeta / nombre if nombre in self.files else None

    def stays_inside(self, carpeta: PurePath, ruta: PurePath) -> bool:
        return carpeta in ruta.parents and ruta.name not in self.outside

    def top_folder(self, carpeta: PurePath, ruta: PurePath) -> str | None:
        if ruta.name in self.into:
            return self.into[ruta.name]
        inside = ruta.relative_to(carpeta).parts if carpeta in ruta.parents else ()
        return inside[0] if len(inside) > 1 else None


class FakeClock:
    """Seconds that move when the test says so."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds
