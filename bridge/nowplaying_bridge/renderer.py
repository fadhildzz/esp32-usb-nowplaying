import os
import time
from datetime import datetime
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from .protocol import BITMAP_HEIGHT, BITMAP_WIDTH, MediaState, normalize_status

SCREEN_WIDTH = BITMAP_WIDTH
SCREEN_HEIGHT = BITMAP_HEIGHT

TITLE_SIZE = 13
ARTIST_SIZE = 10
STATUS_SIZE = 10
CLOCK_SIZE = 26

STATUS_BASELINE = 11
TITLE_BASELINE = 32
ARTIST_BASELINE = 46
CLOCK_BASELINE = 40
DATE_BASELINE = 57

PROGRESS_Y0 = 53
PROGRESS_Y1 = 60

SCROLL_SPEED_PX_PER_SEC = 24.0
SCROLL_GAP_PX = 24.0

_MISSING_CODEPOINT = "\u0378"


def _font_candidates() -> List[str]:
    windir = os.environ.get("WINDIR", r"C:\Windows")
    windows_fonts = [
        os.path.join(windir, "Fonts", "msyh.ttc"),
        os.path.join(windir, "Fonts", "malgun.ttf"),
        os.path.join(windir, "Fonts", "YuGothM.ttc"),
        os.path.join(windir, "Fonts", "meiryo.ttc"),
        os.path.join(windir, "Fonts", "segoeui.ttf"),
        os.path.join(windir, "Fonts", "arial.ttf"),
    ]
    linux_fonts = [
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-VF.otf.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    return windows_fonts + linux_fonts


def _available_font_paths() -> List[str]:
    return [path for path in _font_candidates() if os.path.exists(path)]


def _load_default_font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


class _FontChain:
    """Try candidate fonts per glyph so Japanese/Korean/Chinese all render."""

    def __init__(self, size: int, paths: List[str]):
        self.fonts: List[Tuple[str, ImageFont.ImageFont]] = []
        for path in paths:
            try:
                self.fonts.append((path, ImageFont.truetype(path, size=size)))
            except (OSError, ValueError):
                continue
        if not self.fonts:
            self.fonts.append(("", _load_default_font(size)))
        self._missing_cache = {}
        self._glyph_font_cache = {}

    @staticmethod
    def _mask_signature(font, ch: str):
        mask = font.getmask(ch)
        return mask.size, bytes(mask)

    def font_for_char(self, ch: str):
        cached = self._glyph_font_cache.get(ch)
        if cached is not None:
            return cached

        if ch.isspace():
            font = self.fonts[0][1]
            self._glyph_font_cache[ch] = font
            return font

        chosen = None
        for path, font in self.fonts:
            try:
                signature = self._mask_signature(font, ch)
                width, height = signature[0]
                if width <= 0 or height <= 0:
                    continue
                missing = self._missing_cache.get(path)
                if missing is None:
                    missing = self._mask_signature(font, _MISSING_CODEPOINT)
                    self._missing_cache[path] = missing
                if signature != missing:
                    chosen = font
                    break
            except Exception:
                continue

        if chosen is None:
            chosen = self.fonts[0][1]
        self._glyph_font_cache[ch] = chosen
        return chosen

    def text_width(self, text: str) -> float:
        return sum(self.font_for_char(ch).getlength(ch) for ch in text)

    def draw_text(
        self,
        draw: ImageDraw.ImageDraw,
        x: float,
        baseline_y: float,
        text: str,
        fill: int = 255,
    ) -> float:
        cursor = x
        for ch in text:
            font = self.font_for_char(ch)
            draw.text(
                (round(cursor), round(baseline_y)),
                ch,
                font=font,
                fill=fill,
                anchor="ls",
            )
            cursor += font.getlength(ch)
        return cursor


def _clean_text(text: str, fallback: str) -> str:
    cleaned = (text or "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    cleaned = " ".join(cleaned.split())
    return cleaned if cleaned else fallback


class BitmapRenderer:
    """Render MediaState into a 128x64 1-bit framebuffer (1024 bytes)."""

    def __init__(self) -> None:
        paths = _available_font_paths()
        self._status_font = _FontChain(STATUS_SIZE, paths)
        self._title_font = _FontChain(TITLE_SIZE, paths)
        self._artist_font = _FontChain(ARTIST_SIZE, paths)
        self._clock_font = _FontChain(CLOCK_SIZE, paths)
        self._title: Optional[str] = None
        self._last_time: Optional[float] = None
        self._scroll_offset = 0.0
        self._is_scrolling = False

    @property
    def is_scrolling(self) -> bool:
        return self._is_scrolling

    @staticmethod
    def _clock_shift(wall_time: datetime) -> int:
        """Cycle a 0-2 px offset every minute to avoid OLED burn-in."""
        return wall_time.minute % 3

    def _draw_idle_clock(self, draw: ImageDraw.ImageDraw, wall_time: datetime) -> None:
        shift = self._clock_shift(wall_time)

        clock_text = wall_time.strftime("%H:%M")
        clock_width = self._clock_font.text_width(clock_text)
        self._clock_font.draw_text(
            draw,
            (SCREEN_WIDTH - clock_width) / 2 + shift,
            CLOCK_BASELINE + shift,
            clock_text,
        )

        date_text = wall_time.strftime("%a, %d %b")
        date_width = self._status_font.text_width(date_text)
        self._status_font.draw_text(
            draw,
            (SCREEN_WIDTH - date_width) / 2 + shift,
            DATE_BASELINE + shift,
            date_text,
        )

    @staticmethod
    def _to_bitmap(image) -> bytes:
        return image.convert("1", dither=Image.Dither.NONE).tobytes()

    def render(
        self,
        state: MediaState,
        now: Optional[float] = None,
        wall_time: Optional[datetime] = None,
    ) -> bytes:
        if now is None:
            now = time.monotonic()
        if wall_time is None:
            wall_time = datetime.now()

        status = normalize_status(state.status)
        title = _clean_text(state.title, "Untitled")
        artist = _clean_text(state.artist, "-")

        image = Image.new("L", (SCREEN_WIDTH, SCREEN_HEIGHT), 0)
        draw = ImageDraw.Draw(image)

        # Top status bar
        if status == "PLAY":
            draw.polygon([(2, 2), (2, 11), (10, 6)], fill=255)
            label = "PLAYING"
        elif status == "PAUSE":
            draw.rectangle((2, 2, 4, 11), fill=255)
            draw.rectangle((7, 2, 9, 11), fill=255)
            label = "PAUSED"
        else:
            draw.rectangle((2, 3, 9, 10), fill=255)
            label = "IDLE"
        self._status_font.draw_text(draw, 14, STATUS_BASELINE, label)

        volume = int(state.volume_pct)
        if volume >= 0:
            vol_text = f"V:{max(0, min(100, volume))}%"
            vol_width = self._status_font.text_width(vol_text)
            self._status_font.draw_text(
                draw, SCREEN_WIDTH - round(vol_width), STATUS_BASELINE, vol_text
            )
        draw.line((0, 14, SCREEN_WIDTH - 1, 14), fill=255)

        # Idle mode: digital clock instead of track metadata.
        if status == "STOP":
            self._title = None
            self._scroll_offset = 0.0
            self._is_scrolling = False
            self._draw_idle_clock(draw, wall_time)
            return self._to_bitmap(image)

        title_width = self._title_font.text_width(title)
        scrolling = title_width > SCREEN_WIDTH
        cycle_width = title_width + SCROLL_GAP_PX

        if title != self._title:
            self._title = title
            self._scroll_offset = 0.0
            self._last_time = now
            dt = 0.0
        else:
            prev = self._last_time if self._last_time is not None else now
            dt = min(max(0.0, now - prev), 0.5)
            self._last_time = now

        if scrolling:
            if dt > 0.0:
                self._scroll_offset = (
                    self._scroll_offset + SCROLL_SPEED_PX_PER_SEC * dt
                ) % cycle_width
            else:
                self._scroll_offset %= cycle_width
        else:
            self._scroll_offset = 0.0
        self._is_scrolling = scrolling

        # Title (marquee only when wider than screen)
        if scrolling:
            x1 = -self._scroll_offset
            x2 = x1 + cycle_width
            self._title_font.draw_text(draw, x1, TITLE_BASELINE, title)
            if x2 < SCREEN_WIDTH:
                self._title_font.draw_text(draw, x2, TITLE_BASELINE, title)
        else:
            self._title_font.draw_text(draw, 0, TITLE_BASELINE, title)

        # Artist
        self._artist_font.draw_text(draw, 0, ARTIST_BASELINE, artist)

        # Progress bar
        pct = max(0, min(100, int(state.progress_pct)))
        draw.rectangle((0, PROGRESS_Y0, SCREEN_WIDTH - 1, PROGRESS_Y1), outline=255)
        bar_width = round(124 * pct / 100)
        if bar_width > 0:
            draw.rectangle(
                (2, PROGRESS_Y0 + 2, 1 + bar_width, PROGRESS_Y1 - 2), fill=255
            )

        return self._to_bitmap(image)
