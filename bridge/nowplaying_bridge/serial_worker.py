import logging
import threading
import time
from datetime import datetime
from typing import Callable, Optional

import serial
import serial.tools.list_ports

from .backends.base import MediaBackend
from .protocol import (
    HANDSHAKE_PING,
    HANDSHAKE_PONG,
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
    ):
        self.backend = backend
        self.preferred_port = port
        self.baud = baud
        self.poll_interval = poll_interval
        self.on_status_change = on_status_change
        self.renderer = renderer or BitmapRenderer()

        self._stop_event = threading.Event()
        self._reconnect_event = threading.Event()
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

    def force_reconnect(self) -> None:
        self._reconnect_event.set()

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
            last_dim = False
            last_minute = None
            dirty = True
            next_frame_time = 0.0
            dim_tracker = IdleDimTracker()

            try:
                ser.timeout = 0
                while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                    now = time.monotonic()
                    wall_now = datetime.now()

                    pending = self._read_incoming(ser, pending)

                    if last_state is None or (now - last_poll) >= self.poll_interval:
                        state = self.backend.get_state()
                        last_poll = now
                        normalized = normalize_status(state.status)
                        dim = dim_tracker.update(normalized, now)
                        minute = wall_now.minute if normalized == "STOP" else None
                        if (
                            last_state is None
                            or state != last_state
                            or dim != last_dim
                            or minute != last_minute
                        ):
                            last_state = state
                            last_dim = dim
                            last_minute = minute
                            dirty = True

                    if now >= next_frame_time and (dirty or self.renderer.is_scrolling):
                        bitmap = self.renderer.render(
                            last_state, now=now, wall_time=wall_now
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
