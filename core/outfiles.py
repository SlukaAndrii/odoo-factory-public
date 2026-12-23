"""Read files the agent left in /out without trusting them.

/out is a host directory the container writes. Whatever is there may be a symlink to a host
file, a FIFO, a device or something huge. The dispatcher opens it without following links,
accepts only a regular file and caps the size; anything else is refused, never read.
"""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path


class UnsafeFile(Exception):
    pass


def _open(path: Path, limit: int) -> int | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as exc:            # ELOOP: a symlink; others: no access
        raise UnsafeFile(f"{path.name}: {exc.strerror or exc}") from None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise UnsafeFile(f"{path.name}: not a regular file")
    if st.st_size > limit:
        os.close(fd)
        raise UnsafeFile(f"{path.name}: {st.st_size} bytes > {limit}")
    return fd


def read_text(path: Path, limit: int = 64 * 1024) -> str | None:
    """Text of a regular file in /out, or None if there is none. UnsafeFile otherwise."""
    fd = _open(path, limit)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as fh:
        return fh.read(limit).decode("utf-8", errors="replace")


def copy_in(path: Path, dest: Path, limit: int = 512 * 1024 * 1024) -> Path | None:
    """Copy a regular file from /out into a dispatcher-owned path; the copy is what gets used."""
    fd = _open(path, limit)
    if fd is None:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(fd, "rb") as src, open(dest, "wb") as dst:
        shutil.copyfileobj(src, dst)
    return dest
