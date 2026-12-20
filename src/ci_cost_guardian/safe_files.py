"""Local POSIX file operations anchored at a directory descriptor, with no link following."""

import os
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

from .i18n import tr


class LocalError(ValueError):
    """Trusted user-facing local operation failure. Never include external input."""


def relative(name):
    path = Path(name)
    if (
        not path.parts
        or path.is_absolute()
        or ".." in path.parts
        or any(not c.isprintable() or c == "\\" for c in str(name))
        or any(p.casefold() == ".git" for p in path.parts)
    ):
        raise LocalError(tr("Unsafe path", "Caminho inseguro"))
    return path


def workspace(target):
    path = Path(target)
    if ".." in path.parts or target == "demo" or not path.is_dir():
        raise LocalError(tr("Use a local workspace directory.", "Use uma pasta de trabalho local."))
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise LocalError(tr("Symlink rejected.", "Link simbólico rejeitado."))
    return path.absolute()


@contextmanager
def directory(root, sub=".", *, create=False):
    """Walk each component without following symlinks, including ancestors."""
    if os.name != "posix":
        raise LocalError(tr("Safe writes require POSIX.", "Gravação segura exige POSIX."))
    path = Path(root).absolute()
    if str(sub) != ".":
        path /= relative(sub)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open("/", flags)
    try:
        for i, name in enumerate(path.parts[1:], 1):
            if create and i >= len(Path(root).absolute().parts):
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read(fd, name, limit=2 * 1024 * 1024):
    if relative(name).name != str(name):
        raise ValueError("Unsafe filename")
    with os.fdopen(
        os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb"
    ) as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:
            raise LocalError(tr("Unsafe file or size.", "Arquivo ou tamanho inseguro."))
        content = stream.read(limit + 1)
        if len(content) > limit:
            raise ValueError("File too large")
        return content, st


def write(fd, name, data, *, expected=None, mode=0o600):
    """Sync a private sibling first. Never clobber an unexpected destination."""
    if relative(name).name != str(name):
        raise ValueError("Unsafe filename")
    tmp = ".ccg-" + secrets.token_hex(16)
    handle = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode & 0o777)
            os.fsync(out.fileno())
        if expected is None:
            os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        else:
            old, st = read(fd, name)
            if old != expected or st.st_mode & 0o777 != mode:
                raise LocalError(tr("File conflict.", "Conflito no arquivo."))
            now = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not os.path.samestat(st, now) or st.st_ctime_ns != now.st_ctime_ns:
                raise ValueError("File changed")
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(tmp, dir_fd=fd)
        except FileNotFoundError:
            pass
