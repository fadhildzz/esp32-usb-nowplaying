import unittest

from nowplaying_bridge.protocol import FRAME_BITMAP_SIZE, MediaState
from nowplaying_bridge.renderer import BitmapRenderer


class TestBitmapRenderer(unittest.TestCase):
    def test_render_returns_1024_byte_bitmap(self):
        renderer = BitmapRenderer()
        state = MediaState(
            status="PLAY",
            title="Night Dancer",
            artist="imase",
            progress_pct=40,
            volume_pct=65,
        )
        bitmap = renderer.render(state, now=10.0)
        self.assertIsInstance(bitmap, bytes)
        self.assertEqual(len(bitmap), FRAME_BITMAP_SIZE)
        self.assertTrue(any(bitmap))

    def test_long_title_scrolls_at_frame_tick(self):
        renderer = BitmapRenderer()
        state = MediaState(
            status="PLAY",
            title="This is a very long song title that must scroll smoothly",
            artist="imase",
        )
        first = renderer.render(state, now=100.0)
        self.assertTrue(renderer.is_scrolling)
        second = renderer.render(state, now=100.5)
        self.assertTrue(renderer.is_scrolling)
        self.assertNotEqual(first, second)

    def test_short_title_does_not_scroll(self):
        renderer = BitmapRenderer()
        state = MediaState(status="PLAY", title="Short", artist="imase")
        first = renderer.render(state, now=100.0)
        self.assertFalse(renderer.is_scrolling)
        second = renderer.render(state, now=105.0)
        self.assertFalse(renderer.is_scrolling)
        self.assertEqual(first, second)

    def test_new_long_title_resets_scroll_offset(self):
        renderer = BitmapRenderer()
        long_a = MediaState(status="PLAY", title="First title that is long enough to scroll", artist="A")
        long_b = MediaState(status="PLAY", title="Second title that is also long enough to scroll", artist="B")
        renderer.render(long_a, now=0.0)
        renderer.render(long_a, now=1.0)
        reset_frame = renderer.render(long_b, now=2.0)
        fresh_frame = BitmapRenderer().render(long_b, now=0.0)
        self.assertEqual(reset_frame, fresh_frame)

    def test_progress_and_status_change_bitmap(self):
        renderer = BitmapRenderer()
        base = MediaState(status="PLAY", title="Song", artist="Art", progress_pct=0)
        frame_play_0 = renderer.render(base, now=10.0)
        frame_play_100 = renderer.render(
            MediaState(status="PLAY", title="Song", artist="Art", progress_pct=100),
            now=10.0,
        )
        frame_paused = renderer.render(
            MediaState(status="PAUSE", title="Song", artist="Art", progress_pct=0),
            now=10.0,
        )
        self.assertNotEqual(frame_play_0, frame_play_100)
        self.assertNotEqual(frame_play_0, frame_paused)

    def test_unicode_titles_render_non_empty_bitmaps(self):
        for title in ("夜に駆ける", "방탄소년단", "Café del Mar"):
            with self.subTest(title=title):
                renderer = BitmapRenderer()
                state = MediaState(
                    status="PLAY",
                    title=title,
                    artist="imase",
                    progress_pct=50,
                    volume_pct=70,
                )
                frame = renderer.render(state, now=5.0)
                self.assertEqual(len(frame), FRAME_BITMAP_SIZE)
                self.assertTrue(any(frame))
                fallback = BitmapRenderer().render(
                    MediaState(
                        status="PLAY",
                        title="Untitled",
                        artist="imase",
                        progress_pct=50,
                        volume_pct=70,
                    ),
                    now=5.0,
                )
                self.assertNotEqual(frame, fallback)

    def test_long_unicode_title_scrolls(self):
        renderer = BitmapRenderer()
        state = MediaState(
            status="PLAY",
            title="夜に駆ける 残酷な天使のテーゼ 방탄소년단",
            artist="Various",
        )
        first = renderer.render(state, now=1.0)
        self.assertTrue(renderer.is_scrolling)
        second = renderer.render(state, now=1.5)
        self.assertNotEqual(first, second)

    def test_newlines_are_flattened(self):
        renderer_a = BitmapRenderer()
        renderer_b = BitmapRenderer()
        a = renderer_a.render(MediaState(title="Line1\nLine2", artist="Art"), now=1.0)
        b = renderer_b.render(MediaState(title="Line1 Line2", artist="Art"), now=1.0)
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
