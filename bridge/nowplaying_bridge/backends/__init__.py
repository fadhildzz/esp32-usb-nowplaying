import platform
from .base import MediaBackend


def get_backend() -> MediaBackend:
    system = platform.system()
    if system == "Linux":
        from .linux import LinuxMediaBackend
        return LinuxMediaBackend()
    if system == "Windows":
        from .windows import WindowsMediaBackend
        return WindowsMediaBackend()
    raise NotImplementedError(f"Unsupported OS: {system}")
