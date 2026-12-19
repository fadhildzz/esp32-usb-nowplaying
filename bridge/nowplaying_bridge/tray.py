from PIL import Image, ImageDraw
import pystray
from .serial_worker import SerialBridgeWorker


def _make_icon_image(connected: bool) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (20, 24, 34, 255))
    draw = ImageDraw.Draw(img)
    # Mini OLED frame
    draw.rounded_rectangle((6, 12, 58, 52), radius=8, outline=(180, 200, 230, 255), width=3)
    # Play triangle
    draw.polygon([(22, 22), (22, 42), (38, 32)], fill=(255, 255, 255, 255))
    # Status indicator dot
    dot_color = (46, 204, 113, 255) if connected else (243, 156, 18, 255)
    draw.ellipse((42, 36, 54, 48), fill=dot_color)
    return img


def run_tray(worker: SerialBridgeWorker) -> None:
    icon = pystray.Icon(
        "nowplaying-bridge",
        _make_icon_image(False),
        "ESP32 Now Playing",
    )

    def update_status(connected: bool, detail: str) -> None:
        icon.icon = _make_icon_image(connected)
        icon.title = f"ESP32 Now Playing — {'Connected' if connected else 'Offline'} ({detail})"
        icon.update_menu()

    worker.on_status_change = update_status

    def on_reconnect(_icon, _item):
        worker.force_reconnect()

    def on_toggle_lyrics(_icon, _item):
        worker.toggle_lyrics()

    def on_lyrics_changed(_enabled):
        icon.update_menu()

    worker.on_lyrics_change = on_lyrics_changed

    def on_quit(_icon, _item):
        worker.stop()
        icon.stop()

    icon.menu = pystray.Menu(
        pystray.MenuItem(
            lambda _item: f"Status: {'Connected' if worker.connected else 'Searching'} ({worker.active_port})",
            None,
            enabled=False,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "Show Synced Lyrics",
            on_toggle_lyrics,
            checked=lambda _item: worker.lyrics_enabled,
        ),
        pystray.MenuItem("Reconnect ESP32", on_reconnect),
        pystray.MenuItem("Quit", on_quit),
    )

    worker.start()
    icon.run()
