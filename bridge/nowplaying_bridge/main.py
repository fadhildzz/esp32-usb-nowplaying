import argparse
import logging
import signal
import time
from .backends import get_backend
from .serial_worker import DEFAULT_BAUD, SerialBridgeWorker


def main() -> None:
    parser = argparse.ArgumentParser(
        description="ESP32 USB Now Playing & Media Controller Bridge"
    )
    parser.add_argument("--port", default=None, help="Serial port (e.g., /dev/ttyUSB0 or COM3)")
    parser.add_argument(
        "--baud",
        type=int,
        default=DEFAULT_BAUD,
        help=f"Baud rate (default: {DEFAULT_BAUD})",
    )
    parser.add_argument("--interval", type=float, default=0.4, help="Poll interval in seconds")
    parser.add_argument(
        "--no-lyrics",
        action="store_true",
        help="Disable LRCLIB synced lyrics (Title/Artist layout only)",
    )
    parser.add_argument("--headless", action="store_true", help="Run in CLI mode without System Tray")
    args = parser.parse_args()

    backend = get_backend()
    worker = SerialBridgeWorker(
        backend=backend,
        port=args.port,
        baud=args.baud,
        poll_interval=args.interval,
        lyrics_enabled=not args.no_lyrics,
    )

    if args.headless:
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        worker.on_status_change = lambda ok, detail: print(
            f"[{'OK' if ok else '..'}] {detail}", flush=True
        )
        worker.start()
        try:
            signal.pause() if hasattr(signal, "pause") else _sleep_forever()
        except KeyboardInterrupt:
            pass
        finally:
            worker.stop()
    else:
        from .tray import run_tray
        run_tray(worker)


def _sleep_forever() -> None:
    while True:
        time.sleep(1.0)


if __name__ == "__main__":
    main()
