"""La carpeta de artifacts: lo que el canvas pinta.

Un artifact es un archivo que un agente deja en esta carpeta —casi siempre un
HTML autocontenido— y que la pestaña Canvas del panel muestra en un iframe. El
canvas no sabe nada de nada: es un marco. Lo que se ve lo decide el archivo.

Plana a proposito: sin subcarpetas, sin rutas. Un nombre es un nombre, y lo
que no case con NOMBRE no existe. Asi la ruta HTTP nunca sale de la carpeta.

Folder artifacts (artifact_store.py) live next to these loose files: one
subfolder per artifact, with its manifest and its git history. `listar`
and `borrar` see both kinds. A loose file has no public address: the
migration (artifact_migration.py) folds every loose file into a folder
artifact, and the panel folds one before it goes public; a folder artifact
goes public at its own address (publishing.py, bridge.py). The old `/p/`
links answer with a redirect to that address (server.py).
"""

from __future__ import annotations

import errno
import os
import re
import stat
from pathlib import Path

from ech0_plugin.platform import portable
from ..git import folders as artifact_store
from ...domain.rules import SANDBOX, TIPOS, VISIBLES

NOMBRE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

BIENVENIDA = "bienvenida.html"


def resolver(carpeta: Path, nombre: str) -> Path | None:
    """El archivo de un artifact por su nombre, o None si el nombre no vale,
    no existe o no es de un tipo que se sirva."""
    if not NOMBRE.match(nombre):
        return None
    if Path(nombre).suffix.lower() not in TIPOS:
        return None
    ruta = carpeta / nombre
    if not ruta.is_file():
        return None
    return ruta


def stays_inside(carpeta: Path, ruta: Path) -> bool:
    """Whether `ruta`, with every symlink on its way followed (a chain of links, a `..` in a target), ends in
    `carpeta` itself: a loose file the panel serves is never a link out of the artifacts folder."""
    return os.path.realpath(ruta).startswith(os.path.realpath(carpeta) + os.sep)


def top_folder(carpeta: Path, ruta: Path) -> str | None:
    """The folder directly in `carpeta` that `ruta`'s real path is in, or None (directly in `carpeta`, or out of it)."""
    parts = os.path.relpath(os.path.realpath(ruta), os.path.realpath(carpeta)).split(os.sep)
    return parts[0] if len(parts) > 1 and parts[0] not in (os.curdir, os.pardir) else None


# Whether a file can be opened one folder at a time from a folder's descriptor, refusing a symlink at every step.
_WALK = os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")


def read(carpeta: Path, ruta: Path) -> bytes:
    """The bytes of `ruta`, a file the panel serves from the artifacts folder `carpeta`, all from one descriptor, so
    nothing swapped after a check is read. Its real path must stay in `carpeta` (`stays_inside`); that path is then
    opened from `carpeta`'s descriptor one folder at a time, each step and the file with O_NOFOLLOW (a folder or the
    file swapped for a symlink in between is refused, never followed), and the descriptor must be a regular file with
    one link: a hard link to a file outside the folder is refused too. OSError otherwise. Where the system has no
    `dir_fd` walk (Windows) the real path is opened as it is, and the same checks run on its descriptor."""
    base = os.path.realpath(carpeta)
    real = os.path.realpath(ruta)
    if not real.startswith(base + os.sep):
        raise OSError(errno.ENOENT, f"{ruta} leaves the artifacts folder")
    if _WALK:
        *folders, name = real[len(base) + 1:].split(os.sep)
        here = os.open(base, os.O_RDONLY | portable.O_DIRECTORY)
        try:
            for part in folders:
                inner = os.open(part, os.O_RDONLY | portable.O_DIRECTORY | portable.O_NOFOLLOW, dir_fd=here)
                os.close(here)
                here = inner
            fd = os.open(name, os.O_RDONLY | portable.O_NOFOLLOW | portable.O_NONBLOCK, dir_fd=here)
        finally:
            os.close(here)
        handle = os.fdopen(fd, "rb")
    else:
        handle = open(real, "rb")
    with handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, f"{ruta} is not a regular file")
        if info.st_nlink != 1:
            raise OSError(errno.EMLINK, f"{ruta} has {info.st_nlink} hard links")
        return handle.read()


def tipo_de(ruta: Path) -> str:
    return TIPOS[ruta.suffix.lower()]


def listar(carpeta: Path) -> list[dict]:
    """Los artifacts, el mas reciente primero: loose files (`kind: "file"`)
    and folder artifacts (`kind: "folder"`, artifact_store.list_folders)."""
    if not carpeta.is_dir():
        return []
    salida = []
    for f in carpeta.iterdir():
        if not f.is_file() or not NOMBRE.match(f.name) or f.suffix.lower() not in TIPOS:
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        salida.append(
            {
                "name": f.name,
                "kind": "file",
                "size": st.st_size,
                "modified": st.st_mtime,
                "viewable": f.suffix.lower() in VISIBLES,
            }
        )
    salida.extend(artifact_store.list_folders(carpeta))
    salida.sort(key=lambda a: a["modified"], reverse=True)
    return salida


def asegurar(carpeta: Path) -> None:
    """La carpeta existe. Y la bienvenida de antes, si nadie la tocó, se va.

    El canvas ya no arranca en blanco: arranca en Computer Screen (la
    pantalla en vivo, que sirve el panel y no es un archivo). La bienvenida
    que escribían las versiones anteriores sobra; una que el usuario editó ya
    es suya y se queda.
    """
    try:
        carpeta.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    vieja = carpeta / BIENVENIDA
    try:
        if vieja.is_file() and vieja.read_text(encoding="utf-8") == _bienvenida(carpeta):
            vieja.unlink()
    except (OSError, ValueError):
        pass  # ValueError: not even UTF-8, so somebody changed it and it stays


def borrar(carpeta: Path, nombre: str) -> bool:
    """Borra un artifact. False si no existe.

    A folder artifact is not deleted for good: it moves to `artifacts-trash`
    next to this folder (artifact_store.trash)."""
    if artifact_store.is_folder(carpeta, nombre):
        artifact_store.trash(carpeta, nombre)
        return True
    file = resolver(carpeta, nombre)
    if file is None:
        return False
    file.unlink()
    return True


_WELCOME = (Path(__file__).resolve().parent / "ui" / "welcome.html").read_text(encoding="utf-8")


def _bienvenida(carpeta: Path) -> str:
    """La bienvenida que escribían las versiones anteriores, tal cual: con
    ella se reconoce una que nadie tocó (ver asegurar)."""
    return _WELCOME.format(carpeta=carpeta)
