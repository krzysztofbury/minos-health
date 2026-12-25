"""Heap a judgment hands back before it starts child processes."""

import ctypes


def return_freed_memory() -> None:
    """Hand heap freed by the two builds back before acceptance starts children.

    glibc kept about 20 MiB, which left a child 11 MiB below the container's
    memory limit (#477). Other C libraries lack the call and skip it.
    """
    try:
        trim = ctypes.CDLL(None).malloc_trim
    except AttributeError, OSError:
        return
    trim(0)
