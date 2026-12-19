import logging
import threading
import time
from dataclasses import replace
from datetime import datetime
from typing import Callable, Optional

import serial
import serial.tools.list_ports

from .backends.base import MediaBackend
from .lyrics import LyricsProvider
from .protocol import (
    HANDSHAKE_PING,
    HANDSHAKE_PONG,
    MediaState,
    encode_frame,
    normalize_status,
    parse_device_command,
)
from .renderer import BitmapRenderer

DEFAULT_BAUD = 460800
IDLE_DIM_SECONDS = 60.0
TARGET_FPS = 10.0
FRAME_INTERVAL = 1.0 / TARGET_FPS
LOOP_SLEEP_SECONDS = 0.02

logger = logging.getLogger(__name__)


class IdleDimTracker:
    """Track idle time while playback is not PLAY; dim after threshold."""

    def __init__(self, idle_seconds: float = IDLE_DIM_SECONDS):
        self.idle_seconds = idle_seconds
        self._idle_since: Optional[float] = None

    def update(self, status: str, now: float) -> bool:
        if status == "PLAY":
            self._idle_since = None
            return False
        if self._idle_since is None:
            self._idle_since = now
        return (now - self._idle_since) >= self.idle_seconds


class PositionInterpolator:
    """Interpolate playback position locally between OS polls."""

    SEEK_THRESHOLD_SECONDS = 1.5

    def __init__(self) -> None:
        self._key = None
        self._status = "STOP"
        self._base_position = 0.0
        self._base_time: Optional[float] = None
        self._last_os_position: Optional[float] = None
        self._duration_sec = 0.0

    def _position_at(self, now: float) -> float:
        position = self._base_position
        if self._status == "PLAY" and self._base_time is not None:
            position += max(0.0, now - self._base_time)
        if self._duration_sec > 0.0:
            position = min(position, self._duration_sec)
        return max(0.0, position)

    def update(self, state: MediaState, now: float) -> MediaState:
        status = normalize_status(state.status)
        os_position = max(0.0, float(state.position_sec))
        duration = max(0.0, float(state.duration_sec))
        key = (state.title, state.artist, round(duration, 2))
        predicted = self._position_at(now)
        reanchor = False

        if key != self._key or self._base_time is None:
            reanchor = True
        elif status != self._status:
            reanchor = True
        else:
            os_changed = (
                self._last_os_position is None
                or abs(os_position - self._last_os_position) > 0.05
            )
            if status == "PLAY":
                if (
                    os_changed
                    and abs(os_position - predicted)
                    > self.SEEK_THRESHOLD_SECONDS
                ):
                    reanchor = True
            elif abs(os_position - predicted) > 0.05:
                reanchor = True

        if reanchor:
            self._base_position = os_position
            self._base_time = now

        self._key = key
        self._status = status
        self._duration_sec = duration
        self._last_os_position = os_position
        return replace(state, position_sec=self._position_at(now))


def _media_state_key(state: MediaState):
    return (
        normalize_status(state.status),
        state.title,
        state.artist,
        int(state.progress_pct),
        int(state.volume_pct),
        round(float(state.duration_sec), 2),
    )


class SerialBridgeWorker:
    """Manages ESP32 USB Serial discovery, bidirectional I/O, and auto-reconnect."""

    def __init__(
        self,
        backend: MediaBackend,
        port: Optional[str] = None,
        baud: int = DEFAULT_BAUD,
        poll_interval: float = 0.4,
        on_status_change: Optional[Callable[[bool, str], None]] = None,
        renderer: Optional[BitmapRenderer] = None,
        lyrics_enabled: bool = True,
        lyrics_provider: Optional[LyricsProvider] = None,
        on_lyrics_change: Optional[Callable[[bool], None]] = None,
    ):
        self.backend = backend
        self.preferred_port = port
        self.baud = baud
        self.poll_interval = poll_interval
        self.on_status_change = on_status_change
        self.renderer = renderer or BitmapRenderer()
        self.lyrics_enabled = bool(lyrics_enabled)
        self.lyrics_provider = (
            lyrics_provider if lyrics_provider is not None else LyricsProvider()
        )
        self.on_lyrics_change = on_lyrics_change

        self._stop_event = threading.Event()
        self._reconnect_event = threading.Event()
        self._force_render_event = threading.Event()
        self._lyrics_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.connected = False
        self.active_port = "Searching..."

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        provider = getattr(self, "lyrics_provider", None)
        closer = getattr(provider, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass

    def force_reconnect(self) -> None:
        self._reconnect_event.set()

    def toggle_lyrics(self) -> bool:
        lock = getattr(self, "_lyrics_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._lyrics_lock = lock
        event = getattr(self, "_force_render_event", None)
        if event is None:
            event = threading.Event()
            self._force_render_event = event
        with lock:
            self.lyrics_enabled = not getattr(self, "lyrics_enabled", True)
            enabled = self.lyrics_enabled
        event.set()
        callback = getattr(self, "on_lyrics_change", None)
        if callback:
            try:
                callback(enabled)
            except Exception:
                logger.exception("Lyrics toggle callback failed")
        return enabled

    def _notify(self, connected: bool, detail: str) -> None:
        self.connected = connected
        self.active_port = detail
        if self.on_status_change:
            self.on_status_change(connected, detail)

    def _probe_port(self, port_name: str) -> Optional[serial.Serial]:
        try:
            ser = serial.Serial(port_name, self.baud, timeout=0.2, write_timeout=0.5)
            time.sleep(1.5)
            ser.reset_input_buffer()
            ser.write(f"{HANDSHAKE_PING}\n".encode("ascii"))
            deadline = time.time() + 1.2
            while time.time() < deadline:
                resp = ser.readline().decode("utf-8", errors="ignore").strip()
                if resp == HANDSHAKE_PONG:
                    return ser
            # Fallback: accept explicit user port even if the device missed PING
            if self.preferred_port:
                return ser
            ser.close()
        except (serial.SerialException, OSError):
            pass
        return None

    def _connect(self) -> Optional[serial.Serial]:
        if self.preferred_port:
            return self._probe_port(self.preferred_port)

        candidates = []
        for p in serial.tools.list_ports.comports():
            desc = f"{p.description} {p.device}".lower()
            if any(k in desc for k in ("cp210", "ch340", "usb", "uart", "ttyusb", "ttyacm")):
                candidates.append(p.device)

        for dev in candidates:
            ser = self._probe_port(dev)
            if ser:
                return ser
        return None

    def _dispatch_command(self, line: str) -> None:
        if not line.startswith("CMD:"):
            return
        logger.info("[CMD] %s", line)
        parsed = parse_device_command(line)
        if not parsed:
            return
        action, value = parsed
        if action == "play_pause":
            self.backend.play_pause()
        elif action == "next":
            self.backend.next_track()
        elif action == "prev":
            self.backend.prev_track()
        elif action == "volume" and value is not None:
            self.backend.set_volume(value)
        elif action == "toggle_lyrics":
            self.toggle_lyrics()

    def _read_incoming(self, ser: serial.Serial, pending: bytes) -> bytes:
        waiting = ser.in_waiting
        if not waiting:
            return pending
        chunk = ser.read(waiting)
        if not chunk:
            return pending
        pending += chunk
        while b"\n" in pending:
            raw_line, pending = pending.split(b"\n", 1)
            line = raw_line.decode("utf-8", errors="ignore").strip()
            if line:
                self._dispatch_command(line)
        if len(pending) > 256:
            pending = pending[-256:]
        return pending

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self._notify(False, "Reconnecting...")
            ser = self._connect()
            if not ser:
                self._stop_event.wait(2.0)
                continue

            self._reconnect_event.clear()
            self._notify(True, ser.port)
            pending = b""
            last_poll = 0.0
            last_state = None
            last_key = None
            last_dim = False
            last_minute = None
            last_lyric = ""
            dirty = True
            next_frame_time = 0.0
            dim_tracker = IdleDimTracker()
            position = PositionInterpolator()

            try:
                ser.timeout = 0
                while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                    now = time.monotonic()
                    wall_now = datetime.now()

                    pending = self._read_incoming(ser, pending)
                    if self._force_render_event.is_set():
                        self._force_render_event.clear()
                        dirty = True

                    if last_state is None or (now - last_poll) >= self.poll_interval:
                        state = self.backend.get_state()
                        last_poll = now
                        normalized = normalize_status(state.status)
                        dim = dim_tracker.update(normalized, now)
                        minute = wall_now.minute if normalized == "STOP" else None
                        key = _media_state_key(state)
                        if (
                            last_key is None
                            or key != last_key
                            or dim != last_dim
                            or minute != last_minute
                        ):
                            last_key = key
                            last_dim = dim
                            last_minute = minute
                            dirty = True
                        last_state = state

                    if last_state is not None:
                        render_state = position.update(last_state, now)
                        lyric = ""
                        if self.lyrics_enabled and normalize_status(
                            render_state.status
                        ) in ("PLAY", "PAUSE"):
                            lyric = self.lyrics_provider.get_lyric_line(
                                render_state.title,
                                render_state.artist,
                                render_state.duration_sec,
                                render_state.position_sec,
                            )
                        if lyric != last_lyric:
                            last_lyric = lyric
                            dirty = True
                        render_state = replace(render_state, lyric_line=lyric)
                    else:
                        render_state = None

                    if (
                        render_state is not None
                        and now >= next_frame_time
                        and (dirty or self.renderer.is_scrolling)
                    ):
                        bitmap = self.renderer.render(
                            render_state, now=now, wall_time=wall_now
                        )
                        ser.write(encode_frame(bitmap, dim=last_dim))
                        next_frame_time = now + FRAME_INTERVAL
                        dirty = False

                    self._stop_event.wait(LOOP_SLEEP_SECONDS)
            except (serial.SerialException, OSError):
                pass
            finally:
                try:
                    ser.close()
                except Exception:
                    pass
