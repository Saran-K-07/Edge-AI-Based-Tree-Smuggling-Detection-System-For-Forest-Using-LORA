"""LoRa link for the Pi edge node (SX1278 / Ra-02 over SPI).

The Pi sends ALERT/HB packets and listens for ACKs from the Pico base station.
One worker thread owns the radio: it drains a transmit queue first, then polls
for received packets. This avoids concurrent SPI access from several threads.

Uses Adafruit Blinka + CircuitPython RFM9x (SX1276/77/78/79 family). DIO0 is
not required because packets are received by polling the IRQ flags.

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
import threading
import time
from typing import Callable

from .packets import Packet


class LoraLink:
    def __init__(self, cfg, simulate: bool = False, logger: Callable = print):
        self.cfg = cfg
        self.log = logger
        self.simulate = bool(simulate or not cfg.lora.enabled)
        self._rx: queue.Queue[Packet] = queue.Queue(maxsize=256)
        self._tx: queue.Queue[Packet] = queue.Queue(maxsize=64)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._radio = None

    def start(self) -> None:
        if self.simulate:
            self.log("[lora] SIMULATION mode - no radio hardware in use")
            return
        self._thread = threading.Thread(target=self._run, name="lora", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._close()

    def send(self, packet: Packet) -> bool:
        """Queue a packet for transmission. Returns False if the queue is full."""
        if self.simulate:
            self.log(f"[lora] TX {packet.kind} seq={packet.seq} (simulated)")
            if packet.kind in ("ALERT", "TEST"):
                self._rx.put_nowait(
                    Packet(
                        kind="ACK",
                        node_id="B-SIM",
                        ack_seq=packet.seq,
                        ok=True,
                        rssi=-90.0,
                        snr=7.0,
                    )
                )
            return True
        try:
            self._tx.put_nowait(packet)
            return True
        except queue.Full:
            self.log("[lora] TX queue full, dropping packet")
            return False

    def get(self, timeout: float | None = None) -> Packet | None:
        try:
            return self._rx.get(timeout=timeout)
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
        # On recent Raspberry Pi kernels the SPI driver claims CE0/CE1 as its
        # hardware chip-select, so requesting the same pin through libgpiod
        # fails with EBUSY. SPIDevice accepts cs=None and spidev toggles the
        # kernel-managed CE line automatically for /dev/spidev0.0.
        if lora_cfg.cs_pin in ("CE0", "CE1"):
            cs = None
        else:
            cs = digitalio.DigitalInOut(getattr(board, lora_cfg.cs_pin))
        reset = digitalio.DigitalInOut(getattr(board, lora_cfg.reset_pin))

        radio = adafruit_rfm9x.RFM9x(spi, cs, reset, float(lora_cfg.frequency_mhz))
        radio.tx_power = int(lora_cfg.tx_power_dbm)
        radio.spreading_factor = int(lora_cfg.spreading_factor)
        radio.signal_bandwidth = int(float(lora_cfg.bandwidth_khz) * 1000)
        radio.coding_rate = int(lora_cfg.coding_rate)
        radio.preamble_length = int(lora_cfg.preamble)
        radio.enable_crc = True
        # adafruit_rfm9x always prepends/strips a 4-byte RadioHead header.
        # Use broadcast address so incoming headers are accepted and stripped.
        radio.node = 0xFF
        self._radio = radio
        self.log(
            f"[lora] radio ready: {lora_cfg.frequency_mhz} MHz "
            f"SF{lora_cfg.spreading_factor} BW{lora_cfg.bandwidth_khz} kHz"
        )

    def _close(self) -> None:
        self._radio = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self._radio is None:
                    self._open()

                try:
                    packet = self._tx.get_nowait()
                except queue.Empty:
                    packet = None

                if packet is not None:
                    self._radio.send(packet.encode())
                    self.log(f"[lora] TX {packet.kind} seq={packet.seq}")
                    continue

                raw = self._radio.receive(timeout=0.4)
                if not raw:
                    continue
                received = Packet.decode(
                    raw,
                    rssi=getattr(self._radio, "last_rssi", None),
                    snr=getattr(self._radio, "last_snr", None),
                )
                if received is None:
                    self.log(f"[lora] dropped malformed packet: {raw[:80]!r}")
                    continue
                self._rx.put_nowait(received)
            except Exception as exc:  # hardware or SPI failure: back off and retry
                self.log(f"[lora] radio error: {exc!r}; retrying in 5 s")
                self._close()
                self._stop.wait(5)
