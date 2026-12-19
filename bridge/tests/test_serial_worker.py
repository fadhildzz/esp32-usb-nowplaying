import unittest

from nowplaying_bridge.protocol import HANDSHAKE_PONG, MediaState
from nowplaying_bridge.serial_worker import (
    DEFAULT_BAUD,
    IDLE_DIM_SECONDS,
    IdleDimTracker,
    SerialBridgeWorker,
)


class _DummyBackend:
    def __init__(self):
        self.calls = []

    def get_state(self):
        return MediaState()

    def play_pause(self):
        self.calls.append(("play_pause", None))

    def next_track(self):
        self.calls.append(("next", None))

    def prev_track(self):
        self.calls.append(("prev", None))

    def set_volume(self, pct):
        self.calls.append(("volume", pct))


class TestSerialWorkerHelpers(unittest.TestCase):
    def test_v2_defaults(self):
        self.assertEqual(DEFAULT_BAUD, 460800)
        self.assertEqual(HANDSHAKE_PONG, "PONG:ESP32_NP_V2")
        self.assertEqual(IDLE_DIM_SECONDS, 60.0)

    def test_idle_dim_after_60_seconds(self):
        tracker = IdleDimTracker()
        self.assertFalse(tracker.update("STOP", 100.0))
        self.assertFalse(tracker.update("STOP", 159.999))
        self.assertTrue(tracker.update("STOP", 160.0))

    def test_play_resets_idle_timer(self):
        tracker = IdleDimTracker()
        self.assertFalse(tracker.update("STOP", 0.0))
        self.assertFalse(tracker.update("PLAY", 30.0))
        self.assertFalse(tracker.update("STOP", 40.0))
        self.assertFalse(tracker.update("STOP", 99.0))
        self.assertTrue(tracker.update("STOP", 100.0))

    def test_pause_is_treated_as_idle(self):
        tracker = IdleDimTracker()
        self.assertFalse(tracker.update("PAUSE", 0.0))
        self.assertTrue(tracker.update("PAUSE", 60.0))

    def test_dispatch_device_commands(self):
        worker = SerialBridgeWorker.__new__(SerialBridgeWorker)
        worker.backend = _DummyBackend()

        worker._dispatch_command("CMD:PLAYPAUSE")
        worker._dispatch_command("CMD:NEXT")
        worker._dispatch_command("CMD:PREV")
        worker._dispatch_command("CMD:VOL:80")
        worker._dispatch_command("CMD:VOL:200")
        worker._dispatch_command("RANDOM")

        self.assertEqual(
            worker.backend.calls,
            [
                ("play_pause", None),
                ("next", None),
                ("prev", None),
                ("volume", 80),
                ("volume", 100),
            ],
        )

    def test_dispatch_logs_cmd_lines(self):
        worker = SerialBridgeWorker.__new__(SerialBridgeWorker)
        worker.backend = _DummyBackend()

        with self.assertLogs("nowplaying_bridge.serial_worker", level="INFO") as logs:
            worker._dispatch_command("CMD:NEXT")

        self.assertTrue(any("CMD:NEXT" in line for line in logs.output))
        self.assertEqual(worker.backend.calls, [("next", None)])


if __name__ == "__main__":
    unittest.main()
