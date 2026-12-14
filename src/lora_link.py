"""LoRa link for the gateway (SX1278 / Ra-02 over SPI).

Uses Adafruit Blinka + CircuitPython RFM9x, which talks to the SX1276/77/78/79
family (the Ra-02 is an SX1278). DIO0 wiring is not required because packets
are received by polling the IRQ flags.

Wiring (Raspberry Pi 3B):
    Ra-02 3.3V  -> pin 1  (3V3)
    Ra-02 GND   -> pin 6  (GND)
    Ra-02 SCK   -> pin 23 (GPIO11 / SCLK)
    Ra-02 MISO  -> pin 21 (GPIO9  / MISO)
    Ra-02 MOSI  -> pin 19 (GPIO10 / MOSI)
    Ra-02 NSS   -> pin 24 (GPIO8  / CE0)
    Ra-02 RESET -> pin 22 (GPIO25)
    Antenna     -> 433 MHz quarter wave (~17.3 cm) or proper antenna
"""
from __future__ import annotations

import queue
import random
import threading
import time
from typing import Callable

from .packets import Packet


class LoraLink:
    def __init__(self, cfg, simulate: bool = False, logger: Callable = print):
        self.cfg = cfg
        self.log = logger
        self.simulate = bool(simulate or not cfg.lora.enabled)
        self._queue: queue.Queue[Packet] = queue.Queue(maxsize=256)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._radio = None

    def start(self) -> None:
        if self.simulate:
            self.log("[lora] SIMULATION mode - no radio hardware in use")
        self._thread = threading.Thread(target=self._run, name="lora-rx", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._close()

    def get(self, timeout: float | None = None) -> Packet | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    # ------------------------------------------------------------------ radio
    def _open(self) -> None:
        import board
        import busio
        import digitalio
        import adafruit_rfm9x

        lora_cfg = self.cfg.lora
        spi = busio.SPI(board.SCK, MOSI=board.MOSI, MISO=board.MISO)
        cs = digitalio.DigitalInOut(getattr(board, lora_cfg.cs_pin))
        reset = digitalio.DigitalInOut(getattr(board, lora_cfg.reset_pin))

        radio = adafruit_rfm9x.RFM9x(spi, cs, reset, float(lora_cfg.frequency_mhz))
        radio.tx_power = int(lora_cfg.tx_power_dbm)
        radio.spreading_factor = int(lora_cfg.spreading_factor)
        radio.signal_bandwidth = int(float(lora_cfg.bandwidth_khz) * 1000)
        radio.coding_rate = int(lora_cfg.coding_rate)
        radio.preamble_length = int(lora_cfg.preamble)
        radio.enable_crc = True
        radio.node = int(lora_cfg.sync_word)
        self._radio = radio
        self.log(
            f"[lora] radio ready: {lora_cfg.frequency_mhz} MHz "
            f"SF{lora_cfg.spreading_factor} BW{lora_cfg.bandwidth_khz} kHz"
        )

    def _close(self) -> None:
        self._radio = None

    def _run(self) -> None:
        if self.simulate:
            self._run_simulation()
            return
        while not self._stop.is_set():
            try:
                if self._radio is None:
                    self._open()
                raw = self._radio.receive(timeout=1.0)
                if not raw:
                    continue
                packet = Packet.decode(
                    raw,
                    rssi=getattr(self._radio, "last_rssi", None),
                    snr=getattr(self._radio, "last_snr", None),
                )
                if packet is None:
                    self.log(f"[lora] dropped malformed packet: {raw[:80]!r}")
                    continue
                self._enqueue(packet)
            except Exception as exc:  # hardware or SPI failure: back off and retry
                self.log(f"[lora] receive error: {exc!r}; retrying in 5 s")
                self._close()
                self._stop.wait(5)

    def _run_simulation(self) -> None:
        sim = self.cfg.simulate
        vibe_interval = max(5.0, float(sim.vibe_interval_s))
        hb_interval = max(60.0, float(sim.heartbeat_interval_s))
        next_vibe = time.monotonic() + 3.0
        next_hb = time.monotonic() + hb_interval
        seq = 0
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_vibe:
                seq += 1
                packet = Packet(
                    kind="VIB",
                    node_id="N-SIM",
                    seq=seq,
                    count=random.randint(8, 25),
                    battery_v=12.6,
                    uptime_s=int(now),
                    rssi=-92.0,
                    snr=7.5,
                )
                self._enqueue(packet)
                next_vibe = now + vibe_interval * random.uniform(0.8, 1.2)
            if now >= next_hb:
                seq += 1
                self._enqueue(
                    Packet(
                        kind="HB",
                        node_id="N-SIM",
                        seq=seq,
                        battery_v=12.6,
                        uptime_s=int(now),
                        rssi=-95.0,
                        snr=6.0,
                    )
                )
                next_hb = now + hb_interval
            self._stop.wait(0.2)

    def _enqueue(self, packet: Packet) -> None:
        try:
            self._queue.put_nowait(packet)
        except queue.Full:
            self.log("[lora] queue full, dropping packet")
