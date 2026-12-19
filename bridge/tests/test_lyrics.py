import json
import threading
import time
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

import nowplaying_bridge.lyrics as lyrics


class _FakeResponse:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _wait_cached(provider, title, artist, duration, timeout=2.0):
    key = provider._cache_key(title, artist, duration)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with provider._lock:
            if key in provider._cache:
                return provider._cache[key]
        time.sleep(0.01)
    raise AssertionError("background lyrics fetch did not finish")


class TestParseLrc(unittest.TestCase):
    def test_parses_centiseconds_and_milliseconds(self):
        entries = lyrics.parse_lrc("[00:12.34]Hello\n[01:02.345]World")
        self.assertEqual([text for _, text in entries], ["Hello", "World"])
        self.assertAlmostEqual(entries[0][0], 12.34)
        self.assertAlmostEqual(entries[1][0], 62.345)

    def test_multi_timestamp_line_and_sorting(self):
        lrc = "[00:20.50][00:10.00]Chorus\n[00:05.00]Intro"
        entries = lyrics.parse_lrc(lrc)
        self.assertEqual([text for _, text in entries], ["Intro", "Chorus", "Chorus"])
        self.assertAlmostEqual(entries[0][0], 5.0)
        self.assertAlmostEqual(entries[1][0], 10.0)
        self.assertAlmostEqual(entries[2][0], 20.5)

    def test_metadata_lines_are_ignored(self):
        entries = lyrics.parse_lrc("[ar:Artist]\n[ti:Title]\n[00:01.00]Line")
        self.assertEqual(entries, [(1.0, "Line")])

    def test_empty_input_returns_empty_list(self):
        self.assertEqual(lyrics.parse_lrc(""), [])


class TestSelectLyricLine(unittest.TestCase):
    def test_selects_by_position(self):
        entries = lyrics.parse_lrc(
            "[00:05.00]First\n[00:10.00]Second\n[00:20.00]Third"
        )
        self.assertEqual(lyrics.select_lyric_line(entries, 1.0), "")
        self.assertEqual(lyrics.select_lyric_line(entries, 5.0), "First")
        self.assertEqual(lyrics.select_lyric_line(entries, 9.99), "First")
        self.assertEqual(lyrics.select_lyric_line(entries, 10.0), "Second")
        self.assertEqual(lyrics.select_lyric_line(entries, 19.5), "Second")
        self.assertEqual(lyrics.select_lyric_line(entries, 100.0), "Third")

    def test_empty_entries_return_empty_string(self):
        self.assertEqual(lyrics.select_lyric_line(None, 10.0), "")
        self.assertEqual(lyrics.select_lyric_line([], 10.0), "")


class TestFetchLrc(unittest.TestCase):
    def test_get_request_headers_timeout_and_duration(self):
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append((request, timeout))
            return _FakeResponse({"syncedLyrics": "[00:01.00]Hello"})

        with patch(
            "nowplaying_bridge.lyrics.urllib.request.urlopen",
            side_effect=fake_urlopen,
        ):
            entries = lyrics.fetch_lrc("夜に駆ける", "imase", 214.4)

        self.assertEqual(entries, [(1.0, "Hello")])
        self.assertEqual(len(calls), 1)
        request, timeout = calls[0]
        self.assertEqual(timeout, 2.0)
        self.assertEqual(request.get_header("User-agent"), lyrics.USER_AGENT)
        parsed = urllib.parse.urlparse(request.full_url)
        self.assertEqual(parsed.path, "/api/get")
        query = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(query["track_name"], ["夜に駆ける"])
        self.assertEqual(query["artist_name"], ["imase"])
        self.assertEqual(query["duration"], ["214"])

    def test_404_falls_back_to_search_once(self):
        error = urllib.error.HTTPError(
            "https://lrclib.net/api/get", 404, "Not Found", {}, None
        )
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise error
            return _FakeResponse(
                [
                    {"syncedLyrics": "   "},
                    {"syncedLyrics": "[00:02.00]From search"},
                ]
            )

        with patch(
            "nowplaying_bridge.lyrics.urllib.request.urlopen",
            side_effect=fake_urlopen,
        ):
            entries = lyrics.fetch_lrc("Title", "Artist", 180.0)

        self.assertEqual(entries, [(2.0, "From search")])
        self.assertEqual(len(calls), 2)
        self.assertEqual(urllib.parse.urlparse(calls[0]).path, "/api/get")
        self.assertEqual(urllib.parse.urlparse(calls[1]).path, "/api/search")
        search_query = urllib.parse.parse_qs(
            urllib.parse.urlparse(calls[1]).query
        )
        self.assertEqual(search_query["track_name"], ["Title"])
        self.assertEqual(search_query["artist_name"], ["Artist"])

    def test_network_error_returns_none_safely(self):
        with patch(
            "nowplaying_bridge.lyrics.urllib.request.urlopen",
            side_effect=urllib.error.URLError("offline"),
        ):
            self.assertIsNone(lyrics.fetch_lrc("Title", "Artist", 180.0))

    def test_non_404_http_error_does_not_search(self):
        error = urllib.error.HTTPError(
            "https://lrclib.net/api/get", 500, "Server Error", {}, None
        )
        with patch(
            "nowplaying_bridge.lyrics.urllib.request.urlopen",
            side_effect=error,
        ) as urlopen:
            self.assertIsNone(lyrics.fetch_lrc("Title", "Artist", 180.0))
        self.assertEqual(urlopen.call_count, 1)


class TestLyricsProvider(unittest.TestCase):
    def test_returns_empty_then_caches_lines_and_selection(self):
        calls = []

        def fake_fetch(title, artist, duration):
            calls.append((title, artist, duration))
            return lyrics.parse_lrc("[00:00.00]One\n[00:05.00]Two")

        provider = lyrics.LyricsProvider()
        try:
            with patch.object(lyrics, "fetch_lrc", side_effect=fake_fetch):
                self.assertEqual(
                    provider.get_lyric_line("Song", "Artist", 200.0, 2.0), ""
                )
                _wait_cached(provider, "Song", "Artist", 200.0)

                self.assertEqual(
                    provider.get_lyric_line("Song", "Artist", 200.0, 2.0), "One"
                )
                self.assertEqual(
                    provider.get_lyric_line("Song", "Artist", 200.0, 6.0), "Two"
                )
                self.assertEqual(
                    provider.get_lyric_line("song", "artist", 200.0, 6.0), "Two"
                )
            self.assertEqual(calls, [("Song", "Artist", 200.0)])
        finally:
            provider.close()

    def test_not_found_caches_none_without_retry(self):
        calls = []

        def fake_fetch(title, artist, duration):
            calls.append((title, artist, duration))
            return None

        provider = lyrics.LyricsProvider()
        try:
            with patch.object(lyrics, "fetch_lrc", side_effect=fake_fetch):
                self.assertEqual(
                    provider.get_lyric_line("Missing", "Nobody", 100.0, 1.0), ""
                )
                self.assertIsNone(
                    _wait_cached(provider, "Missing", "Nobody", 100.0)
                )
                self.assertEqual(
                    provider.get_lyric_line("Missing", "Nobody", 100.0, 2.0), ""
                )
                time.sleep(0.05)
            self.assertEqual(len(calls), 1)
        finally:
            provider.close()

    def test_network_error_is_cached_as_none_without_repeat_http(self):
        provider = lyrics.LyricsProvider()
        try:
            with patch(
                "nowplaying_bridge.lyrics.urllib.request.urlopen",
                side_effect=urllib.error.URLError("offline"),
            ) as urlopen:
                self.assertEqual(
                    provider.get_lyric_line("Offline", "Artist", 90.0, 0.0), ""
                )
                self.assertIsNone(
                    _wait_cached(provider, "Offline", "Artist", 90.0)
                )
                self.assertEqual(
                    provider.get_lyric_line("Offline", "Artist", 90.0, 1.0), ""
                )
            self.assertEqual(urlopen.call_count, 1)
        finally:
            provider.close()

    def test_get_lyric_line_is_non_blocking(self):
        started = threading.Event()
        release = threading.Event()

        def slow_fetch(title, artist, duration):
            started.set()
            release.wait(2.0)
            return lyrics.parse_lrc("[00:00.00]Late lyric")

        provider = lyrics.LyricsProvider()
        try:
            with patch.object(lyrics, "fetch_lrc", side_effect=slow_fetch):
                begin = time.monotonic()
                result = provider.get_lyric_line("Slow", "Artist", 120.0, 0.5)
                elapsed = time.monotonic() - begin
                self.assertEqual(result, "")
                self.assertLess(elapsed, 0.1)
                self.assertTrue(started.wait(1.0))
                release.set()
                _wait_cached(provider, "Slow", "Artist", 120.0)
                self.assertEqual(
                    provider.get_lyric_line("Slow", "Artist", 120.0, 0.5),
                    "Late lyric",
                )
        finally:
            release.set()
            provider.close()

    def test_lru_cache_evicts_oldest_beyond_limit(self):
        provider = lyrics.LyricsProvider(cache_max=2)
        try:
            with patch.object(
                lyrics,
                "fetch_lrc",
                side_effect=lambda title, artist, duration: [(0.0, title)],
            ):
                for title in ("A", "B", "C"):
                    provider.get_lyric_line(title, "X", 100.0, 0.0)
                    _wait_cached(provider, title, "X", 100.0)
            key_a = provider._cache_key("A", "X", 100.0)
            key_b = provider._cache_key("B", "X", 100.0)
            key_c = provider._cache_key("C", "X", 100.0)
            with provider._lock:
                self.assertNotIn(key_a, provider._cache)
                self.assertIn(key_b, provider._cache)
                self.assertIn(key_c, provider._cache)
        finally:
            provider.close()


if __name__ == "__main__":
    unittest.main()
