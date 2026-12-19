import asyncio
import re
import sys
import threading
import time
from typing import Optional

from ..protocol import MediaState
from .base import MediaBackend

# WinRT SMTC and pycaw share the serial worker thread. Force MTA before
# comtypes is imported so COM never initializes as STA on that thread.
sys.coinit_flags = 0

_com_state = threading.local()

_RPC_E_CHANGED_MODE = 0x80010106
_RPC_E_CHANGED_MODE_SIGNED = -2147417850
_LAST_VALID_HOLD_SECONDS = 2.0
_TRANSITIONAL_STATUS_CODES = {1, 2}  # OPENED, CHANGING

_KNOWN_AUMIDS = {
    "308046b0af4a39cb": "Firefox",
}
_AUMID_TOKENS = (
    ("firefox", "Firefox"),
    ("brave", "Brave"),
    ("microsoftedge", "Edge"),
    ("msedge", "Edge"),
    ("chrome", "Chrome"),
    ("spotify", "Spotify"),
    ("vlc", "VLC"),
    ("opera", "Opera"),
    ("zen", "Zen"),
)
_RAW_HEX_RE = re.compile(r"^[0-9a-f]{8,}$", re.IGNORECASE)
_GUID_RE = re.compile(
    r"^\{?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}?$",
    re.IGNORECASE,
)
_AUMID_RE = re.compile(r"^[A-Za-z0-9_.-]+![A-Za-z0-9_.!-]+$")


def _ensure_com_initialized() -> None:
    """Initialize MTA once per thread (required for pycaw + WinRT SMTC)."""
    if getattr(_com_state, "initialized", False):
        return
    sys.coinit_flags = 0
    import comtypes

    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError as exc:
        code = getattr(exc, "winerror", None)
        if code not in (_RPC_E_CHANGED_MODE, _RPC_E_CHANGED_MODE_SIGNED):
            return
    _com_state.initialized = True


def _get_endpoint_volume(devices, IAudioEndpointVolume, CLSCTX_ALL):
    """Support both new pycaw (AudioDevice.EndpointVolume) and legacy Activate()."""
    if hasattr(devices, "EndpointVolume"):
        volume = devices.EndpointVolume
        if volume is None:
            raise RuntimeError("Audio device returned no EndpointVolume")
        if not hasattr(volume, "GetMasterVolumeLevelScalar") and hasattr(
            volume, "QueryInterface"
        ):
            volume = volume.QueryInterface(IAudioEndpointVolume)
        return volume

    from ctypes import POINTER, cast

    interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def _friendly_app_name(aumid: str) -> Optional[str]:
    normalized = (aumid or "").strip().lower()
    if not normalized:
        return None
    if normalized in _KNOWN_AUMIDS:
        return _KNOWN_AUMIDS[normalized]
    for token, name in _AUMID_TOKENS:
        if token in normalized:
            return name
    return None


def _is_raw_identifier(value: str) -> bool:
    text = (value or "").strip()
    if not text:
        return False
    return bool(
        _RAW_HEX_RE.fullmatch(text)
        or _GUID_RE.fullmatch(text)
        or _AUMID_RE.fullmatch(text)
    )


def _artist_or_app(artist: str, aumid: str) -> str:
    """Never expose a raw AUMID/GUID/hex id as the artist name."""
    cleaned = (artist or "").strip()
    if cleaned and cleaned != (aumid or "").strip() and not _is_raw_identifier(cleaned):
        return cleaned
    return _friendly_app_name(aumid) or "-"


class WindowsMediaBackend(MediaBackend):
    """Windows 10/11 backend using WinRT SMTC and pycaw."""

    def __init__(self) -> None:
        self._last_valid_state: Optional[MediaState] = None
        self._last_valid_at = 0.0

    @staticmethod
    async def _get_session():
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
        manager = await Manager.request_async()
        return manager.get_current_session()

    @staticmethod
    def _get_volume() -> int:
        try:
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

            _ensure_com_initialized()
            devices = AudioUtilities.GetSpeakers()
            volume = _get_endpoint_volume(devices, IAudioEndpointVolume, CLSCTX_ALL)
            return max(0, min(100, int(round(volume.GetMasterVolumeLevelScalar() * 100))))
        except Exception:
            return -1

    def _hold_last_valid(self, volume: int, now: float) -> Optional[MediaState]:
        cached = self._last_valid_state
        if cached is None or (now - self._last_valid_at) > _LAST_VALID_HOLD_SECONDS:
            return None
        return MediaState(
            status=cached.status,
            title=cached.title,
            artist=cached.artist,
            progress_pct=cached.progress_pct,
            volume_pct=volume,
            position_sec=cached.position_sec,
            duration_sec=cached.duration_sec,
        )

    def get_state(self) -> MediaState:
        volume = self._get_volume()
        try:
            async def fetch():
                session = await self._get_session()
                if not session:
                    return None
                info = await session.try_get_media_properties_async()
                return (
                    info,
                    session.get_playback_info(),
                    session.get_timeline_properties(),
                    getattr(session, "source_app_user_model_id", "") or "",
                )

            fetched = asyncio.run(fetch())
            if fetched is None:
                return MediaState(
                    status="STOP",
                    title="No media playing",
                    artist="-",
                    progress_pct=0,
                    volume_pct=volume,
                )

            info, playback_info, timeline, aumid = fetched
            code = int(playback_info.playback_status)
            title = (getattr(info, "title", "") or "").strip() if info else ""
            artist = _artist_or_app(
                getattr(info, "artist", "") if info else "", aumid
            )
            transitional = code in _TRANSITIONAL_STATUS_CODES or not title
            now = time.monotonic()

            if transitional:
                held = self._hold_last_valid(volume, now)
                if held is not None:
                    return held

            status = "PLAY" if code == 4 else ("PAUSE" if code == 5 else "STOP")
            if not title:
                title = "Untitled"

            duration = (
                max(0.0, timeline.end_time.total_seconds()) if timeline else 0.0
            )
            position = (
                max(0.0, timeline.position.total_seconds()) if timeline else 0.0
            )
            progress = (
                max(0, min(100, int((position / duration) * 100)))
                if duration > 0
                else 0
            )
            state = MediaState(
                status=status,
                title=title,
                artist=artist,
                progress_pct=progress,
                volume_pct=volume,
                position_sec=position,
                duration_sec=duration,
            )
            if not transitional:
                self._last_valid_state = MediaState(
                    status=status,
                    title=title,
                    artist=artist,
                    progress_pct=progress,
                    volume_pct=-1,
                    position_sec=position,
                    duration_sec=duration,
                )
                self._last_valid_at = now
            return state
        except Exception:
            held = self._hold_last_valid(volume, time.monotonic())
            if held is not None:
                return held
            return MediaState(
                status="STOP",
                title="No media playing",
                artist="-",
                progress_pct=0,
                volume_pct=volume,
            )

    def _run_media_action(self, action: str) -> None:
        try:
            async def execute():
                session = await self._get_session()
                if not session:
                    return
                if action == "play_pause":
                    await session.try_toggle_play_pause_async()
                elif action == "next":
                    await session.try_skip_next_async()
                elif action == "prev":
                    await session.try_skip_previous_async()

            asyncio.run(execute())
        except Exception:
            pass

    def play_pause(self) -> None:
        self._run_media_action("play_pause")

    def next_track(self) -> None:
        self._run_media_action("next")

    def prev_track(self) -> None:
        self._run_media_action("prev")

    def set_volume(self, volume_pct: int) -> None:
        try:
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

            _ensure_com_initialized()
            devices = AudioUtilities.GetSpeakers()
            volume = _get_endpoint_volume(devices, IAudioEndpointVolume, CLSCTX_ALL)
            clamped = max(0.0, min(1.0, volume_pct / 100.0))
            volume.SetMasterVolumeLevelScalar(clamped, None)
        except Exception:
            pass
