"""Optional webhook alerting on the Pi node.

SMS is handled by the Pico base station, not here. The Pi only needs to deliver
an optional HTTP notification when it has network access; the primary alert
path is the LoRa uplink.
"""
from __future__ import annotations

import json
import queue
import threading
import urllib.request
from typing import Callable


class Alerter:
    def __init__(self, cfg, logger: Callable = print):
        self.cfg = cfg
        self.log = logger
        self._queue: queue.Queue[dict | None] = queue.Queue(maxsize=64)
        self._thread = threading.Thread(target=self._worker, name="webhook", daemon=True)
        self._thread.start()

    def alert(self, title: str, message: str, image_path: str | None = None) -> None:
        self.log(f"[alert] {title}: {message}")
        if not self.cfg.alerts.webhook_url:
            return
        try:
            self._queue.put_nowait(
                {"title": title, "message": message, "image": image_path}
            )
        except queue.Full:
            self.log("[alert] webhook queue full, dropping notification")

    def close(self) -> None:
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=3)

    def _worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            self._post(self.cfg.alerts.webhook_url, item)

    def _post(self, url: str, item: dict) -> None:
        body = json.dumps(item).encode()
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                response.read(1)
            self.log("[alert] webhook delivered")
        except Exception as exc:
            self.log(f"[alert] webhook failed: {exc!r}")
