"""Kernel-backed file locks for Windows and POSIX; closing a file releases its lock."""
import portalocker


def lock_file(handle, *, blocking=True):
    flags = portalocker.LOCK_EX
    if not blocking:
        flags |= portalocker.LOCK_NB
    try:
        portalocker.lock(handle, flags)
    except portalocker.exceptions.AlreadyLocked as exc:
        if not blocking:
            raise BlockingIOError('Another process holds this lock') from exc
        raise


def unlock_file(handle):
    portalocker.unlock(handle)
