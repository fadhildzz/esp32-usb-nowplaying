import sys
import types
import unittest
from unittest.mock import patch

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


def _fake_modules(devices, events):
    comtypes_mod = types.ModuleType("comtypes")
    comtypes_mod.CLSCTX_ALL = 0x17

    def co_initialize():
        events.append("CoInitialize")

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
        self.assertEqual(events, ["CoInitialize", "GetSpeakers"])
        self.assertFalse(device.activate_called)

    def test_set_volume_new_pycaw_endpoint_volume(self):
        endpoint = _FakeEndpointVolume(0.42)
        device = _FakeNewDevice(endpoint)
        events = []
        modules, _ = _fake_modules(device, events)

        with patch.dict(sys.modules, modules):
            windows_backend.WindowsMediaBackend().set_volume(75)

        self.assertEqual(endpoint.set_calls, [(0.75, None)])
        self.assertEqual(events, ["CoInitialize", "GetSpeakers"])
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
        self.assertEqual(events, ["CoInitialize", "GetSpeakers"])

    def test_com_initialized_once_per_thread(self):
        endpoint = _FakeEndpointVolume(0.50)
        device = _FakeNewDevice(endpoint)
        events = []
        modules, _ = _fake_modules(device, events)

        with patch.dict(sys.modules, modules):
            windows_backend.WindowsMediaBackend._get_volume()
            windows_backend.WindowsMediaBackend._get_volume()

        self.assertEqual(events.count("CoInitialize"), 1)
        self.assertEqual(events.count("GetSpeakers"), 2)


if __name__ == "__main__":
    unittest.main()
