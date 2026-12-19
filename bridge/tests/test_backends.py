import sys
import types
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import nowplaying_bridge.backends.windows as windows_backend
from nowplaying_bridge.backends.linux import LinuxMediaBackend


class TestLinuxBackend(unittest.TestCase):
    def test_preserves_raw_unicode_metadata(self):
        outputs = [
            "Playing||夜に駆ける||imase||30000||60000",
            "Volume: 0.50\n",
        ]
        with patch(
            "nowplaying_bridge.backends.linux.subprocess.check_output",
            side_effect=outputs,
        ):
            state = LinuxMediaBackend().get_state()

        self.assertEqual(state.status, "PLAY")
        self.assertEqual(state.title, "夜に駆ける")
        self.assertEqual(state.artist, "imase")
        self.assertEqual(state.progress_pct, 50)
        self.assertEqual(state.volume_pct, 50)

    def test_korean_title_is_not_transliterated(self):
        outputs = [
            "Paused||방탄소년단||BTS||1000||1000",
            "Volume: 1.00\n",
        ]
        with patch(
            "nowplaying_bridge.backends.linux.subprocess.check_output",
            side_effect=outputs,
        ):
            state = LinuxMediaBackend().get_state()

        self.assertEqual(state.status, "PAUSE")
        self.assertEqual(state.title, "방탄소년단")
        self.assertEqual(state.progress_pct, 100)
        self.assertEqual(state.volume_pct, 100)


class _FakeEndpointVolume:
    def __init__(self, value=0.42):
        self.value = value
        self.set_calls = []

    def GetMasterVolumeLevelScalar(self):
        return self.value

    def SetMasterVolumeLevelScalar(self, scalar, context):
        self.set_calls.append((scalar, context))


class _FakeNewDevice:
    def __init__(self, endpoint):
        self.EndpointVolume = endpoint
        self.activate_called = False

    def Activate(self, *args):
        self.activate_called = True
        raise AssertionError("new pycaw path must not call Activate()")


class _FakeOldDevice:
    def __init__(self, interface):
        self.interface = interface
        self.activate_calls = []

    def Activate(self, iid, clsctx, context):
        self.activate_calls.append((iid, clsctx, context))
        return self.interface


class _RawEndpoint:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.query_calls = []

    def QueryInterface(self, interface):
        self.query_calls.append(interface)
        return self.endpoint


def _fake_modules(devices, events, coinit_error=None):
    comtypes_mod = types.ModuleType("comtypes")
    comtypes_mod.CLSCTX_ALL = 0x17
    comtypes_mod.COINIT_MULTITHREADED = 0x0

    def co_initialize_ex(flags):
        events.append(("CoInitializeEx", flags))
        if coinit_error is not None:
            raise coinit_error

    def co_initialize():
        events.append("CoInitialize")
        raise AssertionError("STA CoInitialize must not be called")

    comtypes_mod.CoInitializeEx = co_initialize_ex
    comtypes_mod.CoInitialize = co_initialize

    class FakeIAudioEndpointVolume:
        _iid_ = "fake-iid"

    class FakeAudioUtilities:
        @staticmethod
        def GetSpeakers():
            events.append("GetSpeakers")
            return devices

    pycaw_mod = types.ModuleType("pycaw.pycaw")
    pycaw_mod.AudioUtilities = FakeAudioUtilities
    pycaw_mod.IAudioEndpointVolume = FakeIAudioEndpointVolume

    pycaw_pkg = types.ModuleType("pycaw")
    pycaw_pkg.__path__ = []
    pycaw_pkg.pycaw = pycaw_mod

    modules = {
        "comtypes": comtypes_mod,
        "pycaw": pycaw_pkg,
        "pycaw.pycaw": pycaw_mod,
    }
    return modules, FakeIAudioEndpointVolume


class _FakeTimeline:
    def __init__(self, duration=200, position=50):
        self.end_time = timedelta(seconds=duration)
        self.position = timedelta(seconds=position)


class _FakePlaybackInfo:
    def __init__(self, status_code):
        self.playback_status = status_code


class _FakeMediaInfo:
    def __init__(self, title, artist):
        self.title = title
        self.artist = artist


class _FakeSession:
    def __init__(self, code, title, artist, aumid=""):
        self._info = _FakeMediaInfo(title, artist)
        self._playback_info = _FakePlaybackInfo(code)
        self._timeline = _FakeTimeline()
        self.source_app_user_model_id = aumid

    async def try_get_media_properties_async(self):
        return self._info

    def get_playback_info(self):
        return self._playback_info

    def get_timeline_properties(self):
        return self._timeline


class TestWindowsBackendVolume(unittest.TestCase):
    def setUp(self):
        windows_backend._com_state.initialized = False

    def test_get_volume_new_pycaw_endpoint_volume(self):
        endpoint = _FakeEndpointVolume(0.42)
        device = _FakeNewDevice(endpoint)
        events = []
        modules, _ = _fake_modules(device, events)

        with patch.dict(sys.modules, modules):
            result = windows_backend.WindowsMediaBackend._get_volume()

        self.assertEqual(result, 42)
        self.assertEqual(events, [("CoInitializeEx", 0), "GetSpeakers"])
        self.assertNotIn("CoInitialize", events)
        self.assertFalse(device.activate_called)

    def test_set_volume_new_pycaw_endpoint_volume(self):
        endpoint = _FakeEndpointVolume(0.42)
        device = _FakeNewDevice(endpoint)
        events = []
        modules, _ = _fake_modules(device, events)

        with patch.dict(sys.modules, modules):
            windows_backend.WindowsMediaBackend().set_volume(75)

        self.assertEqual(endpoint.set_calls, [(0.75, None)])
        self.assertEqual(events, [("CoInitializeEx", 0), "GetSpeakers"])
        self.assertNotIn("CoInitialize", events)
        self.assertFalse(device.activate_called)

    def test_endpoint_volume_query_interface_when_needed(self):
        endpoint = _FakeEndpointVolume(0.80)
        raw_endpoint = _RawEndpoint(endpoint)
        device = _FakeNewDevice(raw_endpoint)
        events = []
        modules, endpoint_cls = _fake_modules(device, events)

        with patch.dict(sys.modules, modules):
            result = windows_backend.WindowsMediaBackend._get_volume()

        self.assertEqual(result, 80)
        self.assertEqual(raw_endpoint.query_calls, [endpoint_cls])

    def test_legacy_pycaw_activate_fallback(self):
        endpoint = _FakeEndpointVolume(0.33)
        interface = object()
        device = _FakeOldDevice(interface)
        events = []
        modules, endpoint_cls = _fake_modules(device, events)

        with patch.dict(sys.modules, modules):
            with patch("ctypes.POINTER", return_value="fake-pointer") as pointer_mock:
                with patch("ctypes.cast", return_value=endpoint) as cast_mock:
                    result = windows_backend.WindowsMediaBackend._get_volume()

        self.assertEqual(result, 33)
        self.assertEqual(device.activate_calls, [("fake-iid", 0x17, None)])
        pointer_mock.assert_called_once_with(endpoint_cls)
        cast_mock.assert_called_once_with(interface, "fake-pointer")
        self.assertEqual(events, [("CoInitializeEx", 0), "GetSpeakers"])
        self.assertNotIn("CoInitialize", events)

    def test_com_initialized_once_per_thread(self):
        endpoint = _FakeEndpointVolume(0.50)
        device = _FakeNewDevice(endpoint)
        events = []
        modules, _ = _fake_modules(device, events)

        with patch.dict(sys.modules, modules):
            windows_backend.WindowsMediaBackend._get_volume()
            windows_backend.WindowsMediaBackend._get_volume()

        self.assertEqual(events.count(("CoInitializeEx", 0)), 1)
        self.assertEqual(events.count("GetSpeakers"), 2)
        self.assertNotIn("CoInitialize", events)

    def test_rpc_e_changed_mode_is_tolerated(self):
        for code in (
            windows_backend._RPC_E_CHANGED_MODE_SIGNED,
            windows_backend._RPC_E_CHANGED_MODE,
        ):
            with self.subTest(code=code):
                windows_backend._com_state.initialized = False
                endpoint = _FakeEndpointVolume(0.25)
                device = _FakeNewDevice(endpoint)
                events = []

                class _ChangedModeError(OSError):
                    winerror = code

                modules, _ = _fake_modules(device, events, coinit_error=_ChangedModeError())
                with patch.dict(sys.modules, modules):
                    first = windows_backend.WindowsMediaBackend._get_volume()
                    second = windows_backend.WindowsMediaBackend._get_volume()

                self.assertEqual((first, second), (25, 25))
                self.assertEqual(events.count(("CoInitializeEx", 0)), 1)
                self.assertNotIn("CoInitialize", events)


class TestWindowsArtistFallback(unittest.TestCase):
    def test_empty_artist_uses_known_app_friendly_name(self):
        cases = {
            "308046B0AF4A39CB": "Firefox",
            "BraveSoftware.BraveBrowser": "Brave",
            "Chrome": "Chrome",
            "MSEdge": "Edge",
            "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify": "Spotify",
            "VideoLAN.VLC": "VLC",
            "OperaSoftware.Opera": "Opera",
            "Zen Browser": "Zen",
        }
        for aumid, expected in cases.items():
            with self.subTest(aumid=aumid):
                self.assertEqual(windows_backend._artist_or_app("", aumid), expected)

    def test_raw_hex_guid_or_aumid_is_never_shown_as_artist(self):
        raws = (
            "308046B0AF4A39CB",
            "{12345678-1234-1234-1234-1234567890AB}",
            "Unknown.App_123!App",
        )
        for raw in raws:
            with self.subTest(raw=raw):
                self.assertEqual(windows_backend._artist_or_app(raw, "unknown"), "-")

    def test_firefox_aumid_replaces_raw_hex_artist(self):
        self.assertEqual(
            windows_backend._artist_or_app(
                "308046B0AF4A39CB", "308046B0AF4A39CB"
            ),
            "Firefox",
        )

    def test_normal_artist_is_preserved(self):
        self.assertEqual(
            windows_backend._artist_or_app("imase", "308046B0AF4A39CB"),
            "imase",
        )
        self.assertEqual(windows_backend._artist_or_app("", ""), "-")


class TestWindowsBackendState(unittest.TestCase):
    def _get_state_with(self, backend, session, volume=55):
        with patch.object(
            windows_backend.WindowsMediaBackend,
            "_get_session",
            new=AsyncMock(return_value=session),
        ), patch.object(
            windows_backend.WindowsMediaBackend,
            "_get_volume",
            return_value=volume,
        ):
            return backend.get_state()

    def test_transitional_state_holds_last_valid_for_two_seconds(self):
        backend = windows_backend.WindowsMediaBackend()
        playing = _FakeSession(4, "Song A", "Artist A", "SpotifyAB.SpotifyMusic")
        first = self._get_state_with(backend, playing, 55)
        self.assertEqual(first.status, "PLAY")
        self.assertEqual(first.title, "Song A")
        self.assertEqual(first.volume_pct, 55)

        transitioning = _FakeSession(2, "", "")
        held = self._get_state_with(backend, transitioning, 60)
        self.assertEqual(held.status, "PLAY")
        self.assertEqual(held.title, "Song A")
        self.assertEqual(held.artist, "Artist A")
        self.assertEqual(held.volume_pct, 60)

        backend._last_valid_at -= 2.5
        expired = self._get_state_with(backend, transitioning, 60)
        self.assertEqual(expired.status, "STOP")
        self.assertEqual(expired.title, "Untitled")

    def test_empty_artist_falls_back_to_browser_name(self):
        backend = windows_backend.WindowsMediaBackend()
        session = _FakeSession(4, "YouTube video", "", "308046B0AF4A39CB")
        state = self._get_state_with(backend, session, 30)
        self.assertEqual(state.title, "YouTube video")
        self.assertEqual(state.artist, "Firefox")


if __name__ == "__main__":
    unittest.main()
