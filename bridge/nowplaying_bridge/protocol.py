from dataclasses import dataclass
from typing import Optional, Tuple


HANDSHAKE_PING = "PING"
HANDSHAKE_PONG = "PONG:ESP32_NP_V2"
VALID_STATUSES = {"PLAY", "PAUSE", "STOP"}

FRAME_MAGIC = b"\xAA\x55\x46\x52"
FRAME_FLAG_DIM = 0x02
BITMAP_WIDTH = 128
BITMAP_HEIGHT = 64
FRAME_BITMAP_SIZE = BITMAP_WIDTH * BITMAP_HEIGHT // 8  # 1024 bytes
FRAME_HEADER_SIZE = len(FRAME_MAGIC) + 1
FRAME_SIZE = FRAME_HEADER_SIZE + FRAME_BITMAP_SIZE  # 1029 bytes


@dataclass(frozen=True)
class MediaState:
    status: str = "STOP"
    title: str = "No media playing"
    artist: str = "-"
    progress_pct: int = 0
    volume_pct: int = -1
    position_sec: float = 0.0
    duration_sec: float = 0.0
    lyric_line: str = ""


def normalize_status(status: str) -> str:
    return status if status in VALID_STATUSES else "STOP"


def encode_frame(bitmap: bytes, dim: bool = False) -> bytes:
    """Build a v2 serial frame: magic + flags + 128x64 1-bit bitmap."""
    if len(bitmap) != FRAME_BITMAP_SIZE:
        raise ValueError(
            f"bitmap must be {FRAME_BITMAP_SIZE} bytes, got {len(bitmap)}"
        )
    flags = FRAME_FLAG_DIM if dim else 0x00
    return FRAME_MAGIC + bytes((flags,)) + bitmap


def parse_device_command(raw_line: str) -> Optional[Tuple[str, Optional[int]]]:
    """Parse incoming ESP32 command lines into (action, optional_value)."""
    line = raw_line.strip()
    if not line.startswith("CMD:"):
        return None
    if line == "CMD:PLAYPAUSE":
        return ("play_pause", None)
    if line == "CMD:NEXT":
        return ("next", None)
    if line == "CMD:PREV":
        return ("prev", None)
    if line == "CMD:MODE":
        return ("toggle_lyrics", None)
    if line.startswith("CMD:VOL:"):
        try:
            val = int(line.split(":", 2)[2])
            return ("volume", max(0, min(100, val)))
        except ValueError:
            return None
    return None
