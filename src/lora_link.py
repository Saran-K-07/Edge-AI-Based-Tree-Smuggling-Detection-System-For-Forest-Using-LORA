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
        import adafruit_rfm9x
        import board
        import digitalio
        import spidev

        lora_cfg = self.cfg.lora
        cs_index = {"CE0": 0, "CE1": 1}.get(lora_cfg.cs_pin)
        if cs_index is None:
            raise ValueError(
                f"LoRa cs_pin must be CE0 or CE1 (hardware SPI CS), got {lora_cfg.cs_pin!r}"
            )
        reset = digitalio.DigitalInOut(getattr(board, lora_cfg.reset_pin))

        class _HardwareCsRFM9x(adafruit_rfm9x.RFM9x):
            """RFM9x using one spidev transfer per SX127x operation.

            The kernel SPI driver owns CE0/CE1 and toggles the hardware chip
            select per ioctl. The stock Blinka driver drives CS through a GPIO
            (fails with EBUSY on kernels >= 6.6) and splits reads/writes across
            two ioctls; deasserting CS between address and data resets the
            SX127x transaction and returns 0x00. Single xfer2 transfers keep
            CS asserted for the whole register/FIFO access.
            """

            def __init__(self, reset_pin, frequency_mhz: float, baudrate: int = 5_000_000):
                raw = spidev.SpiDev()
                raw.open(0, cs_index)
                raw.max_speed_hz = baudrate
                raw.mode = 0
                self._raw = raw
                # Parent builds an unused SPIDevice; all radio I/O goes
                # through the overridden _read_into/_write_from/_write_u8.
                super().__init__(None, None, reset_pin, frequency_mhz, baudrate=baudrate)

            def _transfer(self, data: list[int]) -> list[int]:
                return self._raw.xfer2(data)

            def _read_into(self, address, buf, length=None) -> None:
                if length is None:
                    length = len(buf)
                resp = self._transfer([address & 0x7F] + [0x00] * length)
                for i in range(length):
                    buf[i] = resp[i + 1]

            def _write_from(self, address, buf, length=None) -> None:
                if length is None:
                    length = len(buf)
                self._transfer([(address | 0x80) & 0xFF] + [buf[i] for i in range(length)])

            def _write_u8(self, address, val) -> None:
                self._transfer([(address | 0x80) & 0xFF, val & 0xFF])

            def close(self) -> None:
                raw = getattr(self, "_raw", None)
                if raw is not None:
                    raw.close()
                    self._raw = None

        radio = _HardwareCsRFM9x(reset, float(lora_cfg.frequency_mhz))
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
        if self._radio is not None:
            try:
                self._radio.close()
            except Exception:
                pass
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
