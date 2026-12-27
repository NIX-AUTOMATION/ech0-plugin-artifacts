"""A stand-in for what Windows' `os` answers, for the tests that run ECH0's Windows branches on this computer.

There is no Windows here. `windows_os(monkeypatch)` makes this process answer as native Windows does wherever the
plugins' path asks the system something POSIX and Windows spell differently:

- `kernel.portable.windows()` is True, and its open flags Windows has not are 0;
- no folder can be opened as a descriptor (`os.open` of a folder is refused, as Windows refuses it), and nothing takes
  `dir_fd`, `src_dir_fd` or `dst_dir_fd` (NotImplementedError, as there);
- `os.pread`, `os.pwrite`, `os.fchmod`, `os.geteuid`, `os.getuid`, `os.getpgid`, `os.killpg` are not there;
- `fcntl`, `pwd`, `grp`, `termios` and `resource` cannot be imported; `msvcrt` locks for real between descriptors;
- a file's mode and owner say nothing: every folder reads 0777, every file 0666, every owner 0;
- a descriptor from `os.open` without `portable.O_BINARY` is in text mode: each raw `os.read` or `os.write` on one is
  noted in `raw_text` (on Windows those bytes would not be the file's);
- `os.rename` onto a file that exists is refused (FileExistsError); `os.replace` is the one that replaces, a file
  with a file only (never a folder);
- only `os.stat` takes `follow_symlinks` (Python 3.12 on Windows): `os.chmod(..., follow_symlinks=False)` and the
  others raise NotImplementedError;
- a file's access list is the stand-in's: private unless the test puts its path in `open`.

What it cannot stand in for (a file another program holds open, an antivirus, the real access lists, long paths) only a
real Windows proves.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
import types

from ech0_plugin.platform import portable, win32

GONE = ("pread", "pwrite", "fchmod", "fchown", "chown", "geteuid", "getuid", "getegid", "getgid", "getpgid", "killpg",
        "setsid", "getsid", "mkfifo", "O_NOFOLLOW", "O_CLOEXEC", "O_DIRECTORY", "O_NONBLOCK")
MISSING_MODULES = ("fcntl", "pwd", "grp", "termios", "resource")
DIR_FD_NAMES = ("dir_fd", "src_dir_fd", "dst_dir_fd")
# Windows' own value of O_BINARY; `kernel.portable.O_BINARY` is this under the stand-in (0 on a Mac).
O_BINARY = 0x8000


class WindowsOs:
    def __init__(self) -> None:
        self.open: set[str] = set()
        self.made_private: list[tuple[str, bool]] = []
        self.locks: dict[tuple[int, int], int] = {}
        # Descriptors `os.open` gave without O_BINARY, and each raw os.read or os.write on one: on Windows those
        # bytes would not be the file's.
        self.text_mode: dict[int, str] = {}
        self.raw_text: list[str] = []


def _no_dir_fd(real, name):
    def call(*args, **kwargs):
        for key in DIR_FD_NAMES:
            if kwargs.get(key) is not None:
                raise NotImplementedError(f"{key} unavailable on this platform")
            kwargs.pop(key, None)
        # Python 3.12 on Windows: only os.stat takes follow_symlinks; os.chmod, os.access, os.link and os.utime
        # raise NotImplementedError when it is given as False.
        if kwargs.get("follow_symlinks") is False:
            raise NotImplementedError(f"{name}: follow_symlinks unavailable on this platform")
        kwargs.pop("follow_symlinks", None)
        return real(*args, **kwargs)

    call.__name__ = name
    return call


def windows_os(monkeypatch) -> WindowsOs:
    state = WindowsOs()
    real_open, real_stat, real_lstat, real_fstat = os.open, os.stat, os.lstat, os.fstat
    real_rename, real_listdir, real_scandir, real_close = os.rename, os.listdir, os.scandir, os.close

    def as_windows(st: os.stat_result) -> os.stat_result:
        kind = stat.S_IFMT(st.st_mode)
        mode = kind | (0o777 if stat.S_ISDIR(st.st_mode) else 0o666)
        # The times keep their nanoseconds (what tells one write of a file from the next); owner and group are 0.
        return os.stat_result((mode, st.st_ino, st.st_dev, st.st_nlink, 0, 0, st.st_size, int(st.st_atime),
                               int(st.st_mtime), int(st.st_ctime)),
                              {"st_atime": st.st_atime, "st_mtime": st.st_mtime, "st_ctime": st.st_ctime,
                               "st_atime_ns": st.st_atime_ns, "st_mtime_ns": st.st_mtime_ns,
                               "st_ctime_ns": st.st_ctime_ns})

    def open_(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        if isinstance(path, int):
            raise TypeError("open: path should be string, bytes or os.PathLike, not int")
        try:
            is_folder = stat.S_ISDIR(real_stat(path).st_mode)
        except OSError:
            is_folder = False
        if is_folder:
            raise PermissionError(13, "Permission denied", os.fspath(path))
        fd = real_open(path, flags & ~O_BINARY, mode)
        # Windows opens a descriptor in text mode unless O_BINARY is asked: os.read and os.write on it then change
        # line ends and stop at a Ctrl-Z. (A file object made over it, os.fdopen, sets binary mode itself.)
        if flags & O_BINARY:
            state.text_mode.pop(fd, None)
        else:
            state.text_mode[fd] = os.fspath(path)
        return fd

    def raw(real, name):
        def call(fd, *args):
            if fd in state.text_mode:
                frame = sys._getframe(1)
                where = f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_lineno}"
                state.raw_text.append(f"os.{name} at {where} on {os.path.basename(state.text_mode[fd])}")
            return real(fd, *args)

        return call

    def close_(fd):
        state.text_mode.pop(fd, None)
        return real_close(fd)

    def stat_(path, *, dir_fd=None, follow_symlinks=True):
        if dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        return as_windows(real_stat(path, follow_symlinks=follow_symlinks))

    def lstat_(path, *, dir_fd=None):
        if dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        return as_windows(real_lstat(path))

    def rename_(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        if src_dir_fd is not None or dst_dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        if os.path.lexists(dst):
            raise FileExistsError(17, "Cannot create a file when that file already exists", os.fspath(dst))
        return real_rename(src, dst)

    def listdir_(path="."):
        if isinstance(path, int):
            raise TypeError("listdir: path should be string, bytes, os.PathLike or None, not int")
        return real_listdir(path)

    def scandir_(path="."):
        if isinstance(path, int):
            raise TypeError("scandir: path should be string, bytes, os.PathLike or None, not int")
        return real_scandir(path)

    real_replace = os.replace

    def replace_(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        if src_dir_fd is not None or dst_dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        # Windows replaces a file with a file; it never replaces a folder, nor anything with a folder.
        if os.path.lexists(dst) and (os.path.isdir(dst) or os.path.isdir(src)):
            raise PermissionError(13, "Access is denied", os.fspath(dst))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "open", open_)
    monkeypatch.setattr(os, "replace", replace_)
    monkeypatch.setattr(os, "close", close_)
    monkeypatch.setattr(os, "read", raw(os.read, "read"))
    monkeypatch.setattr(os, "write", raw(os.write, "write"))
    monkeypatch.setattr(portable, "O_BINARY", O_BINARY)
    monkeypatch.setattr(os, "stat", stat_)
    monkeypatch.setattr(os, "lstat", lstat_)
    monkeypatch.setattr(os, "fstat", lambda fd: as_windows(real_fstat(fd)))
    monkeypatch.setattr(os, "rename", rename_)
    monkeypatch.setattr(os, "listdir", listdir_)
    monkeypatch.setattr(os, "scandir", scandir_)
    for name in ("mkdir", "unlink", "remove", "rmdir", "link", "chmod", "readlink", "symlink", "utime",
                 "access"):
        monkeypatch.setattr(os, name, _no_dir_fd(getattr(os, name), name))
    for name in GONE:
        if hasattr(os, name):
            monkeypatch.delattr(os, name)
    for name in ("O_NOFOLLOW", "O_CLOEXEC", "O_DIRECTORY", "O_NONBLOCK"):
        monkeypatch.setattr(portable, name, 0)
    for name in MISSING_MODULES:
        monkeypatch.setitem(sys.modules, name, None)

    # msvcrt: a byte-range lock that really excludes another descriptor of the same file, in this process.
    fake = types.ModuleType("msvcrt")
    fake.LK_LOCK, fake.LK_NBLCK, fake.LK_UNLCK, fake.LK_RLCK, fake.LK_NBRLCK = 1, 2, 0, 3, 4

    def locking(fd, mode, n):
        st = real_fstat(fd)
        key = (st.st_dev, st.st_ino)
        if mode == fake.LK_UNLCK:
            if state.locks.get(key) == fd:
                del state.locks[key]
            return
        holder = state.locks.get(key)
        if holder is not None and holder != fd:
            try:
                theirs = real_fstat(holder)
                still = (theirs.st_dev, theirs.st_ino) == key
            except OSError:
                still = False
            # Closed (or its number given to another file since): Windows lets go of a lock when its descriptor closes.
            if still:
                raise OSError(36, "Resource deadlock avoided")
        state.locks[key] = fd

    fake.locking = locking
    monkeypatch.setitem(sys.modules, "msvcrt", fake)

    monkeypatch.setattr(portable, "windows", lambda: True)
    monkeypatch.setattr(win32, "private", lambda path: os.fspath(path) not in state.open)
    monkeypatch.setattr(win32, "make_private",
                        lambda path, folder=False: (state.made_private.append((os.fspath(path), folder)),
                                                    state.open.discard(os.fspath(path)))[0])
    # tempfile's own flags carry O_BINARY on Windows (mkstemp gives a binary descriptor there).
    import tempfile

    monkeypatch.setattr(tempfile, "_bin_openflags", tempfile._bin_openflags | O_BINARY)
    # shutil picked its descriptor-based rmtree at import, on this Mac; Windows' has only the path-based one.
    if hasattr(shutil, "_use_fd_functions"):
        monkeypatch.setattr(shutil, "_use_fd_functions", False)
    return state
