"""Lightweight non-blocking synced lyrics provider (LRCLIB, stdlib only)."""

import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Tuple

USER_AGENT = (
    "esp32-usb-nowplaying/2.0 "
    "(https://github.com/fadhildzz/esp32-usb-nowplaying)"
)
LRCLIB_API_BASE = "https://lrclib.net/api"
REQUEST_TIMEOUT_SECONDS = 2.0
CACHE_MAX_SONGS = 32

LrcLine = Tuple[float, str]

_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


def parse_lrc(lrc_text: str) -> List[LrcLine]:
    """Parse LRC text into sorted (timestamp_sec, lyric) entries."""
    if not lrc_text:
        return []
    entries: List[LrcLine] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_LRC_TIME_RE.finditer(raw_line))
        if not matches:
            continue
        lyric = _LRC_TIME_RE.sub("", raw_line).strip()
        for match in matches:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            fraction_text = match.group(3)
            fraction = (
                int(fraction_text) / (10 ** len(fraction_text))
                if fraction_text
                else 0.0
            )
            entries.append((minutes * 60 + seconds + fraction, lyric))
    entries.sort(key=lambda entry: entry[0])
    return entries


def select_lyric_line(lines: Optional[List[LrcLine]], position_sec: float) -> str:
    """Return the active lyric line at position_sec, or empty if none yet."""
    if not lines:
        return ""
    position = max(0.0, float(position_sec))
    current = ""
    for timestamp, text in lines:
        if timestamp > position:
            break
        current = text
    return current


def _build_url(endpoint: str, params: dict) -> str:
    query = urllib.parse.urlencode(params)
    return f"{LRCLIB_API_BASE}/{endpoint}?{query}"


def _request_json(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(
        request, timeout=REQUEST_TIMEOUT_SECONDS
    ) as response:
        payload = response.read()
    return json.loads(payload.decode("utf-8"))


def fetch_lrc(
    title: str, artist: str, duration_sec: float
) -> Optional[List[LrcLine]]:
    """Fetch synced lyrics from LRCLIB; returns None on miss or error."""
    duration = int(round(max(0.0, float(duration_sec or 0.0))))
    get_url = _build_url(
        "get",
        {
            "track_name": title,
            "artist_name": artist,
            "duration": duration,
        },
    )

    try:
        data = _request_json(get_url)
        lrc = data.get("syncedLyrics") if isinstance(data, dict) else None
        if isinstance(lrc, str) and lrc.strip():
            return parse_lrc(lrc)
        return None
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            return None
    except Exception:
        return None

    try:
        search_url = _build_url(
            "search",
            {
                "track_name": title,
                "artist_name": artist,
            },
        )
        results = _request_json(search_url)
        if isinstance(results, list):
            for item in results:
                if not isinstance(item, dict):
                    continue
                lrc = item.get("syncedLyrics")
                if isinstance(lrc, str) and lrc.strip():
                    return parse_lrc(lrc)
    except Exception:
        return None
    return None


class LyricsProvider:
    """Non-blocking LRCLIB lookup with a 32-song LRU cache."""

    def __init__(
        self,
        cache_max: int = CACHE_MAX_SONGS,
        executor: Optional[ThreadPoolExecutor] = None,
    ) -> None:
        self._cache_max = max(1, int(cache_max))
        self._cache: "OrderedDict[Tuple[str, str, int], Optional[List[LrcLine]]]" = (
            OrderedDict()
        )
        self._pending = set()
        self._lock = threading.Lock()
        self._executor = executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="lrclib"
        )

    @staticmethod
    def _cache_key(title: str, artist: str, duration_sec: float):
        return (
            (title or "").strip().casefold(),
            (artist or "").strip().casefold(),
            int(round(max(0.0, float(duration_sec or 0.0)))),
        )

    def get_lyric_line(
        self,
        title: str,
        artist: str,
        duration_sec: float,
        position_sec: float,
    ) -> str:
        """Return the current lyric line instantly, fetching in background."""
        clean_title = (title or "").strip()
        if not clean_title or clean_title == "No media playing":
            return ""
        clean_artist = (artist or "").strip()
        duration = max(0.0, float(duration_sec or 0.0))
        key = self._cache_key(clean_title, clean_artist, duration)

        with self._lock:
            if key in self._cache:
                lines = self._cache[key]
                self._cache.move_to_end(key)
                return select_lyric_line(lines, position_sec)
            if key in self._pending:
                return ""
            self._pending.add(key)

        try:
            self._executor.submit(
                self._fetch_and_store,
                key,
                clean_title,
                clean_artist,
                duration,
            )
        except RuntimeError:
            with self._lock:
                self._pending.discard(key)
        return ""

    def _fetch_and_store(
        self,
        key: Tuple[str, str, int],
        title: str,
        artist: str,
        duration_sec: float,
    ) -> None:
        lines: Optional[List[LrcLine]] = None
        try:
            lines = fetch_lrc(title, artist, duration_sec)
        except Exception:
            lines = None
        finally:
            with self._lock:
                self._pending.discard(key)
                self._cache[key] = lines
                self._cache.move_to_end(key)
                while len(self._cache) > self._cache_max:
                    self._cache.popitem(last=False)

    def close(self) -> None:
        self._executor.shutdown(wait=False)
