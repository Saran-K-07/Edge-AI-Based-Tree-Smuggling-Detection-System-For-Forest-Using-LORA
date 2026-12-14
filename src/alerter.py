"""Alert delivery: console, SMS through SIM800L, optional HTTP webhook.

SMS sending can take 10-30 seconds on a 2G network, so it runs on a worker
thread and never blocks the detection loop. Failures are logged, not raised.

SIM800L wiring (Pi 3B):
    SIM800L VCC -> dedicated buck converter set to 4.0 V (2 A peak) + 1000 uF
    SIM800L GND -> common ground
    SIM800L TXD -> Pi pin 10 (GPIO15 / RXD)
    SIM800L RXD -> Pi pin 8  (GPIO14 / TXD) through a 1k/2k divider
    Enable UART: raspi-config -> Serial Port -> login shell NO, hardware YES
"""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.request
from typing import Callable


class Alerter:
    def __init__(self, cfg, logger: Callable = print):
        self.cfg = cfg
        self.log = logger
        self._queue: queue.Queue[dict | None] = queue.Queue(maxsize=64)
        self._thread = threading.Thread(target=self._worker, name="alerter", daemon=True)
        self._thread.start()

    def alert(self, title: str, message: str, image_path: str | None = None) -> None:
        self.log(f"[alert] {title}: {message}")
        try:
            self._queue.put_nowait(
                {"title": title, "message": message, "image": image_path}
            )
        except queue.Full:
            self.log("[alert] queue full, dropping alert delivery")

    def close(self) -> None:
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=3)

    # ----------------------------------------------------------------- worker
    def _worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            sms_cfg = self.cfg.alerts
            if sms_cfg.sms_enabled and sms_cfg.phone_numbers:
                for number in sms_cfg.phone_numbers:
                    self._send_sms(str(number), item["message"])
            if sms_cfg.webhook_url:
                self._post_webhook(sms_cfg.webhook_url, item)

    def _send_sms(self, number: str, message: str) -> None:
        try:
            import serial
        except ImportError:
            self.log("[alert] pyserial not installed; SMS skipped")
            return

        cfg = self.cfg.alerts
        text = message[:155].replace("\n", " ")
        try:
            with serial.Serial(cfg.sim800_port, int(cfg.sim800_baud), timeout=2) as port:
                if not self._at(port, "AT"):
                    self.log("[alert] SIM800L not responding to AT")
                    return
                self._at(port, "AT+CMGF=1")
                port.write(f'AT+CMGS="{number}"\r'.encode())
                time.sleep(0.5)
                if b">" not in port.read(64):
                    self.log(f"[alert] SIM800L did not prompt for {number}")
                    return
                port.write(text.encode() + b"\x1a")
                deadline = time.time() + 25
                response = b""
                while time.time() < deadline:
                    response += port.read(64)
                    if b"+CMGS" in response or b"ERROR" in response:
                        break
                if b"+CMGS" in response:
                    self.log(f"[alert] SMS sent to {number}")
                else:
                    self.log(f"[alert] SMS failed to {number}: {response[-80:]!r}")
        except Exception as exc:
            self.log(f"[alert] SMS error for {number}: {exc!r}")

    @staticmethod
    def _at(port, command: str, timeout: float = 3.0) -> bool:
        port.reset_input_buffer()
        port.write(f"{command}\r".encode())
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = port.readline()
            if b"OK" in line:
                return True
            if b"ERROR" in line:
                return False
        return False

    def _post_webhook(self, url: str, item: dict) -> None:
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
