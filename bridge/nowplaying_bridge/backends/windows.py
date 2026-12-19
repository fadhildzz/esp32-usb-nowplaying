import asyncio
import threading
from ..protocol import MediaState
from .base import MediaBackend


_com_state = threading.local()


def _ensure_com_initialized() -> None:
    """Initialize COM once per thread (required for pycaw from worker threads)."""
    if getattr(_com_state, "initialized", False):
        return
    import comtypes

    comtypes.CoInitialize()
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


class WindowsMediaBackend(MediaBackend):
    """Windows 10/11 backend using WinRT SMTC and pycaw."""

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

    def get_state(self) -> MediaState:
        status, title, artist, pct = "STOP", "No media playing", "-", 0
        try:
            async def fetch():
                session = await self._get_session()
                if not session:
                    return "STOP", "No media playing", "-", 0
                info = await session.try_get_media_properties_async()
                pb = session.get_playback_info()
                tl = session.get_timeline_properties()
                code = int(pb.playback_status)
                st = "PLAY" if code == 4 else ("PAUSE" if code == 5 else "STOP")
                dur = tl.end_time.total_seconds()
                pos = tl.position.total_seconds()
                progress = max(0, min(100, int((pos / dur) * 100))) if dur > 0 else 0
                return (
                    st,
                    (info.title or "").strip() or "Untitled",
                    (info.artist or "").strip() or "-",
                    progress,
                )

            status, title, artist, pct = asyncio.run(fetch())
        except Exception:
            pass

        return MediaState(
            status=status,
            title=title,
            artist=artist,
            progress_pct=pct,
            volume_pct=self._get_volume(),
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
