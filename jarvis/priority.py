"""Which thread Windows runs first. What you're waiting for goes ahead of builds and browsers; the index goes behind."""
import contextlib
import os

HIGHEST, ABOVE_NORMAL, NORMAL, BELOW_NORMAL = 2, 1, 0, -1


def set_thread(level):
    """Set this thread's priority. Returns what it was, or None if it couldn't be changed."""
    if os.name != "nt":
        return None
    import ctypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentThread.restype = ctypes.c_void_p  # a 64-bit handle: cut to 32 bits, every call fails silently
    kernel.GetThreadPriority.argtypes = [ctypes.c_void_p]
    kernel.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
    thread = kernel.GetCurrentThread()
    old = kernel.GetThreadPriority(thread)
    return old if kernel.SetThreadPriority(thread, level) else None


@contextlib.contextmanager
def ahead(level=ABOVE_NORMAL):
    """This thread goes first for a moment."""
    old = set_thread(level)
    try:
        yield
    finally:
        if old is not None:
            set_thread(old)
