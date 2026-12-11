"""The one ``os.open`` the package calls: a descriptor is binary on every platform.

The Windows CRT opens a descriptor in TEXT mode unless ``O_BINARY`` is passed, so
``os.write`` turns ``\\n`` into ``\\r\\n`` and ``os.read`` drops ``\\r`` and stops at
Ctrl-Z. A byte-exact record written that way never compares equal again: a watch probe
record on Windows ended ``}\\r\\n`` and was never acknowledged. POSIX has no text mode and
no ``O_BINARY``, so there this is ``os.open`` unchanged.
"""

import os


def binary(flags):
    """``flags`` with ``O_BINARY`` added where the platform has it, read at call time."""
    return flags | getattr(os, "O_BINARY", 0)


def open_fd(path, flags, *args, **kwargs):
    """``os.open`` with :func:`binary` flags; ``mode`` and ``dir_fd`` pass through as given."""
    return os.open(path, binary(flags), *args, **kwargs)
