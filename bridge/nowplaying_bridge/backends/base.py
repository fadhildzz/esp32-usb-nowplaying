from abc import ABC, abstractmethod
from ..protocol import MediaState


class MediaBackend(ABC):
    @abstractmethod
    def get_state(self) -> MediaState:
        """Return current OS media playback metadata and master volume."""

    @abstractmethod
    def play_pause(self) -> None:
        """Toggle play/pause on the active media session."""

    @abstractmethod
    def next_track(self) -> None:
        """Skip to the next track."""

    @abstractmethod
    def prev_track(self) -> None:
        """Return to the previous track."""

    @abstractmethod
    def set_volume(self, volume_pct: int) -> None:
        """Set master system volume (0-100)."""
