import unittest

from nowplaying_bridge.protocol import (
    BITMAP_HEIGHT,
    BITMAP_WIDTH,
    FRAME_BITMAP_SIZE,
    FRAME_FLAG_DIM,
    FRAME_HEADER_SIZE,
    FRAME_MAGIC,
    FRAME_SIZE,
    HANDSHAKE_PING,
    HANDSHAKE_PONG,
    MediaState,
    encode_frame,
    normalize_status,
    parse_device_command,
)


class TestProtocol(unittest.TestCase):
    def test_frame_constants(self):
        self.assertEqual(HANDSHAKE_PING, "PING")
        self.assertEqual(HANDSHAKE_PONG, "PONG:ESP32_NP_V2")
        self.assertEqual(FRAME_MAGIC, b"\xAA\x55\x46\x52")
        self.assertEqual(FRAME_FLAG_DIM, 0x02)
        self.assertEqual((BITMAP_WIDTH, BITMAP_HEIGHT), (128, 64))
        self.assertEqual(FRAME_BITMAP_SIZE, 1024)
        self.assertEqual(FRAME_HEADER_SIZE, 5)
        self.assertEqual(FRAME_SIZE, 1029)

    def test_encode_frame_normal(self):
        bitmap = bytes(range(256)) * 4
        frame = encode_frame(bitmap)
        self.assertEqual(len(frame), FRAME_SIZE)
        self.assertEqual(frame[:4], FRAME_MAGIC)
        self.assertEqual(frame[4], 0x00)
        self.assertEqual(frame[5:], bitmap)

    def test_encode_frame_dim_flag(self):
        bitmap = bytes([0x5A]) * FRAME_BITMAP_SIZE
        frame = encode_frame(bitmap, dim=True)
        self.assertEqual(frame[:4], FRAME_MAGIC)
        self.assertEqual(frame[4], FRAME_FLAG_DIM)
        self.assertEqual(frame[5:], bitmap)

    def test_encode_frame_rejects_wrong_bitmap_size(self):
        with self.assertRaises(ValueError):
            encode_frame(b"\x00" * (FRAME_BITMAP_SIZE - 1))
        with self.assertRaises(ValueError):
            encode_frame(b"\x00" * (FRAME_BITMAP_SIZE + 1))

    def test_media_state_defaults(self):
        state = MediaState()
        self.assertEqual(state.status, "STOP")
        self.assertEqual(state.title, "No media playing")
        self.assertEqual(state.artist, "-")
        self.assertEqual(state.progress_pct, 0)
        self.assertEqual(state.volume_pct, -1)
        self.assertEqual(state.position_sec, 0.0)
        self.assertEqual(state.duration_sec, 0.0)
        self.assertEqual(state.lyric_line, "")

    def test_normalize_status(self):
        self.assertEqual(normalize_status("PLAY"), "PLAY")
        self.assertEqual(normalize_status("PAUSE"), "PAUSE")
        self.assertEqual(normalize_status("STOP"), "STOP")
        self.assertEqual(normalize_status("UNKNOWN"), "STOP")

    def test_parse_device_command(self):
        self.assertEqual(parse_device_command("CMD:PLAYPAUSE\n"), ("play_pause", None))
        self.assertEqual(parse_device_command("CMD:NEXT"), ("next", None))
        self.assertEqual(parse_device_command("CMD:PREV"), ("prev", None))
        self.assertEqual(parse_device_command("CMD:MODE"), ("toggle_lyrics", None))
        self.assertEqual(parse_device_command("CMD:MODE\r\n"), ("toggle_lyrics", None))
        self.assertEqual(parse_device_command("CMD:VOL:75"), ("volume", 75))
        self.assertEqual(parse_device_command("CMD:VOL:150"), ("volume", 100))
        self.assertEqual(parse_device_command("CMD:VOL:-10"), ("volume", 0))
        self.assertIsNone(parse_device_command("CMD:VOL:abc"))
        self.assertIsNone(parse_device_command("RANDOM"))


if __name__ == "__main__":
    unittest.main()
