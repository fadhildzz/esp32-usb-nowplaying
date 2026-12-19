import re
import subprocess
from ..protocol import MediaState
from .base import MediaBackend


class LinuxMediaBackend(MediaBackend):
    """Linux backend using MPRIS (playerctl) and PipeWire (wpctl)."""

    def get_state(self) -> MediaState:
        status, title, artist, pct, vol = "STOP", "No media playing", "-", 0, -1
        position_sec, duration_sec = 0.0, 0.0

        try:
            out = subprocess.check_output(
                [
                    "playerctl",
                    "metadata",
                    "--format",
                    "{{status}}||{{title}}||{{artist}}||{{position}}||{{mpris:length}}",
                ],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.5,
            ).strip()
            parts = out.split("||")
            if len(parts) == 5:
                st = parts[0].lower()
                if "play" in st:
                    status = "PLAY"
                elif "pause" in st:
                    status = "PAUSE"
                else:
                    status = "STOP"
                title = parts[1].strip() or "Untitled"
                artist = parts[2].strip() or "-"
                pos_us = int(parts[3]) if parts[3].isdigit() else 0
                length_us = int(parts[4]) if parts[4].isdigit() else 0
                position_sec = max(0.0, pos_us / 1_000_000.0)
                duration_sec = max(0.0, length_us / 1_000_000.0)
                if length_us > 0:
                    pct = max(0, min(100, int((pos_us / length_us) * 100)))
        except Exception:
            pass

        try:
            vout = subprocess.check_output(
                ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.3,
            )
            match = re.search(r"([0-9.]+)", vout)
            if match:
                vol = max(0, min(100, int(round(float(match.group(1)) * 100))))
        except Exception:
            pass

        return MediaState(
            status=status,
            title=title,
            artist=artist,
            progress_pct=pct,
            volume_pct=vol,
            position_sec=position_sec,
            duration_sec=duration_sec,
        )

    def play_pause(self) -> None:
        subprocess.Popen(["playerctl", "play-pause"], stderr=subprocess.DEVNULL)

    def next_track(self) -> None:
        subprocess.Popen(["playerctl", "next"], stderr=subprocess.DEVNULL)

    def prev_track(self) -> None:
        subprocess.Popen(["playerctl", "previous"], stderr=subprocess.DEVNULL)

    def set_volume(self, volume_pct: int) -> None:
        clamped = max(0, min(100, int(volume_pct)))
        subprocess.Popen(
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{clamped}%"],
            stderr=subprocess.DEVNULL,
        )
