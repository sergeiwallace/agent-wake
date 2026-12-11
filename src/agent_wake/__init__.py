"""Route events to AI coding sessions and wake them, on Linux, macOS and Windows."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("agent-wake")
except PackageNotFoundError:
    __version__ = "0.0.0"
