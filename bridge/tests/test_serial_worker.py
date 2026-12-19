import unittest

from nowplaying_bridge.protocol import HANDSHAKE_PONG, MediaState
from nowplaying_bridge.serial_worker import (
    DEFAULT_BAUD,
    IDLE_DIM_SECONDS,
    IdleDimTracker,
    PositionInterpolator,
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

    def test_dispatch_mode_toggles_lyrics_and_forces_render(self):
        worker = SerialBridgeWorker.__new__(SerialBridgeWorker)
        worker.backend = _DummyBackend()
        events = []
        worker.on_lyrics_change = events.append

        worker._dispatch_command("CMD:MODE")
        self.assertFalse(worker.lyrics_enabled)
        self.assertTrue(worker._force_render_event.is_set())
        self.assertEqual(events, [False])

        worker._dispatch_command("CMD:MODE")
        self.assertTrue(worker.lyrics_enabled)
        self.assertEqual(events, [False, True])


class TestPositionInterpolator(unittest.TestCase):
    def test_play_interpolates_between_polls(self):
        interpolator = PositionInterpolator()
        state = MediaState(
            status="PLAY",
            title="Song",
            artist="Art",
            position_sec=10.0,
            duration_sec=100.0,
        )
        first = interpolator.update(state, 100.0)
        self.assertAlmostEqual(first.position_sec, 10.0)
        later = interpolator.update(state, 100.5)
        self.assertAlmostEqual(later.position_sec, 10.5)

    def test_pause_does_not_advance_position(self):
        interpolator = PositionInterpolator()
        paused = MediaState(
            status="PAUSE",
            title="Song",
            artist="Art",
            position_sec=20.0,
            duration_sec=100.0,
        )
        interpolator.update(paused, 10.0)
        later = interpolator.update(paused, 12.0)
        self.assertAlmostEqual(later.position_sec, 20.0)

    def test_track_change_resets_position(self):
        interpolator = PositionInterpolator()
        song_a = MediaState(
            status="PLAY",
            title="A",
            artist="X",
            position_sec=10.0,
            duration_sec=100.0,
        )
        song_b = MediaState(
            status="PLAY",
            title="B",
            artist="Y",
            position_sec=0.0,
            duration_sec=200.0,
        )
        interpolator.update(song_a, 0.0)
        interpolator.update(song_a, 5.0)
        changed = interpolator.update(song_b, 5.0)
        self.assertAlmostEqual(changed.position_sec, 0.0)

    def test_os_seek_resets_interpolated_position(self):
        interpolator = PositionInterpolator()
        state = MediaState(
            status="PLAY",
            title="Song",
            artist="Art",
            position_sec=10.0,
            duration_sec=300.0,
        )
        interpolator.update(state, 0.0)
        interpolator.update(state, 1.0)
        seeked = MediaState(
            status="PLAY",
            title="Song",
            artist="Art",
            position_sec=100.0,
            duration_sec=300.0,
        )
        updated = interpolator.update(seeked, 1.1)
        self.assertAlmostEqual(updated.position_sec, 100.0)
        later = interpolator.update(seeked, 2.1)
        self.assertAlmostEqual(later.position_sec, 101.0)


if __name__ == "__main__":
    unittest.main()
