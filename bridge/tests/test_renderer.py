import unittest
from datetime import datetime

from PIL import Image

from nowplaying_bridge.protocol import FRAME_BITMAP_SIZE, MediaState
from nowplaying_bridge.renderer import (
    LYRIC_MAX_WIDTH,
    SCREEN_WIDTH,
    BitmapRenderer,
)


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
        a = renderer_a.render(
            MediaState(status="PLAY", title="Line1\nLine2", artist="Art"), now=1.0
        )
        b = renderer_b.render(
            MediaState(status="PLAY", title="Line1 Line2", artist="Art"), now=1.0
        )
        self.assertEqual(a, b)

    def test_stop_status_renders_idle_clock_without_scrolling(self):
        renderer = BitmapRenderer()
        state = MediaState(
            status="STOP",
            title="A very long title that would otherwise scroll across the OLED",
            artist="imase",
            progress_pct=25,
            volume_pct=42,
        )
        frame = renderer.render(
            state, now=10.0, wall_time=datetime(2026, 12, 19, 14, 5)
        )
        self.assertEqual(len(frame), FRAME_BITMAP_SIZE)
        self.assertTrue(any(frame))
        self.assertFalse(renderer.is_scrolling)

    def test_idle_clock_replaces_track_metadata(self):
        wall_time = datetime(2026, 12, 19, 14, 5)
        playback = dict(
            title="Same Title",
            artist="Same Artist",
            progress_pct=50,
            volume_pct=42,
        )
        stop_frame = BitmapRenderer().render(
            MediaState(status="STOP", **playback), now=10.0, wall_time=wall_time
        )
        play_frame = BitmapRenderer().render(
            MediaState(status="PLAY", **playback), now=10.0, wall_time=wall_time
        )
        self.assertNotEqual(stop_frame, play_frame)

    def test_idle_clock_updates_each_minute(self):
        renderer = BitmapRenderer()
        state = MediaState(status="STOP", volume_pct=42)
        first = renderer.render(
            state, now=0.0, wall_time=datetime(2026, 12, 19, 14, 5)
        )
        second = renderer.render(
            state, now=60.0, wall_time=datetime(2026, 12, 19, 14, 6)
        )
        self.assertNotEqual(first, second)

    def test_idle_clock_pixel_shift_cycles_zero_to_two(self):
        self.assertEqual(
            BitmapRenderer._clock_shift(datetime(2026, 12, 19, 14, 0)), 0
        )
        self.assertEqual(
            BitmapRenderer._clock_shift(datetime(2026, 12, 19, 14, 1)), 1
        )
        self.assertEqual(
            BitmapRenderer._clock_shift(datetime(2026, 12, 19, 14, 2)), 2
        )
        self.assertEqual(
            BitmapRenderer._clock_shift(datetime(2026, 12, 19, 14, 3)), 0
        )

    def test_lyric_wrapping_splits_japanese_without_spaces(self):
        renderer = BitmapRenderer()
        japanese = (
            "\u591c\u306b\u99c6\u3051\u308b\u6b8b\u9177\u306a\u5929\u4f7f"
            "\u306e\u30c6\u30fc\u30bc\u541b\u306e\u540d\u524d"
        )
        lines = renderer._wrap_lyric_lines(japanese)
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(lines))
        for line in lines:
            self.assertLessEqual(renderer._lyric_font.text_width(line), LYRIC_MAX_WIDTH)

    def test_lyric_wrapping_splits_latin_text(self):
        renderer = BitmapRenderer()
        text = "This Latin lyric line wraps neatly"
        lines = renderer._wrap_lyric_lines(text)
        self.assertEqual(len(lines), 2)
        self.assertEqual(" ".join(lines), text)
        for line in lines:
            self.assertLessEqual(renderer._lyric_font.text_width(line), LYRIC_MAX_WIDTH)

    def test_lyric_wraps_max_three_lines_with_ascii_ellipsis(self):
        renderer = BitmapRenderer()
        text = (
            "This is a very long lyric line that should wrap across three compact "
            "lines and then end with three dots at the end because it keeps going"
        )
        lines = renderer._wrap_lyric_lines(text)
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[-1].endswith("..."))
        for line in lines:
            self.assertLessEqual(renderer._lyric_font.text_width(line), LYRIC_MAX_WIDTH)

    def test_lyric_line_renders_full_unicode_without_scrolling(self):
        renderer = BitmapRenderer()
        state = MediaState(
            status="PLAY",
            title="A very long title that would normally scroll across the OLED",
            artist="imase",
            lyric_line=(
                "\u591c\u306b\u99c6\u3051\u308b\u6b8b\u9177\u306a\u5929\u4f7f"
                "\u306e\u30c6\u30fc\u30bc\u541b\u306e\u540d\u524d"
            ),
            progress_pct=50,
            volume_pct=42,
        )
        frame = renderer.render(state, now=10.0)
        self.assertEqual(len(frame), FRAME_BITMAP_SIZE)
        self.assertTrue(any(frame))
        self.assertFalse(renderer.is_scrolling)

        image = Image.frombytes("1", (128, 64), frame)
        self.assertIsNotNone(image.crop((0, 17, 128, 61)).getbbox())
        self.assertIsNotNone(image.crop((0, 62, 128, 64)).getbbox())

    def test_lyric_pixels_never_touch_top_line_or_bottom_progress(self):
        long_text = (
            "\u591c\u306b\u99c6\u3051\u308b\u6b8b\u9177\u306a\u5929\u4f7f"
            "\u306e\u30c6\u30fc\u30bc\u541b\u306e\u540d\u524d\u3092\u53eb\u3093"
            "\u3067\u308b This is a long Latin tail that wraps into more lines"
        )
        shared = dict(
            status="PLAY",
            title="Title",
            artist="Artist",
            progress_pct=50,
            volume_pct=42,
        )
        image_a = Image.frombytes(
            "1",
            (128, 64),
            BitmapRenderer().render(
                MediaState(lyric_line="Short lyric", **shared), now=10.0
            ),
        )
        image_b = Image.frombytes(
            "1",
            (128, 64),
            BitmapRenderer().render(
                MediaState(lyric_line=long_text, **shared), now=10.0
            ),
        )

        # Top bar rows 0..15 are identical no matter the lyric content.
        self.assertEqual(
            image_a.crop((0, 0, 128, 16)).tobytes(),
            image_b.crop((0, 0, 128, 16)).tobytes(),
        )
        # y=15 is the solid top border line; y=16 is an empty gap.
        for x in range(SCREEN_WIDTH):
            self.assertTrue(bool(image_a.getpixel((x, 15))))
            self.assertFalse(bool(image_a.getpixel((x, 16))))
        # Lyric sub-canvas ends at y=60; row 61 is an empty gap before progress.
        self.assertIsNotNone(image_b.crop((0, 17, 128, 61)).getbbox())
        self.assertIsNone(image_b.crop((0, 61, 128, 62)).getbbox())
        # y=62..63 contain only the solid 50% progress fill (x=0..63).
        for y in (62, 63):
            row = [bool(image_b.getpixel((x, y))) for x in range(SCREEN_WIDTH)]
            self.assertEqual(row, [x < 64 for x in range(SCREEN_WIDTH)])

        image_zero = Image.frombytes(
            "1",
            (128, 64),
            BitmapRenderer().render(
                MediaState(
                    lyric_line=long_text,
                    status="PLAY",
                    title="Title",
                    artist="Artist",
                    progress_pct=0,
                    volume_pct=42,
                ),
                now=10.0,
            ),
        )
        self.assertIsNone(image_zero.crop((0, 62, 128, 64)).getbbox())

    def test_lyric_block_is_vertically_centered_in_subcanvas(self):
        frame = BitmapRenderer().render(
            MediaState(
                status="PLAY",
                title="Title",
                artist="Artist",
                lyric_line="Centered lyric",
                progress_pct=0,
                volume_pct=42,
            ),
            now=10.0,
        )
        image = Image.frombytes("1", (128, 64), frame)
        bbox = image.crop((0, 17, 128, 61)).getbbox()
        self.assertIsNotNone(bbox)
        top_margin = bbox[1]
        bottom_margin = 44 - bbox[3]
        self.assertLessEqual(abs(top_margin - bottom_margin), 1)

    def test_pause_lyrics_and_empty_lyrics_fallback(self):
        renderer = BitmapRenderer()
        base = MediaState(
            status="PAUSE",
            title="Song",
            artist="Artist",
            progress_pct=25,
            volume_pct=42,
        )
        fallback = renderer.render(base, now=10.0)
        lyrics = BitmapRenderer().render(
            MediaState(
                status="PAUSE",
                title="Song",
                artist="Artist",
                lyric_line="Paused on a lyric line",
                progress_pct=25,
                volume_pct=42,
            ),
            now=10.0,
        )
        self.assertNotEqual(fallback, lyrics)

        play_without_lyrics = BitmapRenderer().render(
            MediaState(
                status="PLAY",
                title="Song",
                artist="Artist",
                lyric_line="",
                progress_pct=25,
                volume_pct=42,
            ),
            now=10.0,
        )
        title_layout = BitmapRenderer().render(
            MediaState(
                status="PLAY",
                title="Song",
                artist="Artist",
                progress_pct=25,
                volume_pct=42,
            ),
            now=10.0,
        )
        self.assertEqual(play_without_lyrics, title_layout)


if __name__ == "__main__":
    unittest.main()
