"""Vibration and sound sensing on the Raspberry Pi edge node.

- Vibration: SW-18010P switch on a GPIO with a pull-up. Pulses are counted per
  one-second window; several windows above threshold trigger an event.
- Sound: KY-037 digital output (DO) on a GPIO. The module's comparator is set
  with its potentiometer; the node measures the fraction of the window the
  output is active, which suits sustained chainsaw noise better than a single
  spike.

Both sensors are polled in one thread. Polling at 200 Hz costs a few percent of
one Pi core and avoids depending on RPi.GPIO, which is not present on every
Raspberry Pi OS release.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .filters import Cooldown


@dataclass
class SensorEvent:
    kind: str  # "vibration" | "sound"
    value: float
    ts: float

    @property
    def flag(self) -> str:
        return "V" if self.kind == "vibration" else "S"


class SensorHub:
    def __init__(self, cfg, simulate: bool = False, logger: Callable = print):
        self.cfg = cfg
        self.log = logger
        self.simulate = simulate
        self._queue: queue.Queue[SensorEvent] = queue.Queue(maxsize=128)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._vib_windows = 0
        self._sound_windows = 0
        self._vib_cooldown = Cooldown(float(cfg.sensors.vibration.cooldown_s))
        self._sound_cooldown = Cooldown(float(cfg.sensors.sound.cooldown_s))
        self._pins = None

    def start(self) -> None:
        if not self.simulate:
            try:
                self._setup_pins()
            except Exception as exc:
                self.log(f"[sensors] GPIO setup failed ({exc!r}); simulating")
                self.simulate = True
        if self.simulate:
            self.log("[sensors] SIMULATION mode - synthetic vibration/sound events")
        self._thread = threading.Thread(target=self._run, name="sensors", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self._pins:
            for pin in self._pins:
                try:
                    pin.deinit()
                except Exception:
                    pass

    def get(self, timeout: float | None = None) -> SensorEvent | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    # ------------------------------------------------------------------- pins
    def _setup_pins(self) -> None:
        import board
        import digitalio

        vib_cfg = self.cfg.sensors.vibration
        sound_cfg = self.cfg.sensors.sound

        vibration = digitalio.DigitalInOut(getattr(board, vib_cfg.pin))
        vibration.direction = digitalio.Direction.INPUT
        vibration.pull = (
            digitalio.Pull.UP if vib_cfg.active_low else digitalio.Pull.DOWN
        )

        sound = digitalio.DigitalInOut(getattr(board, sound_cfg.pin))
        sound.direction = digitalio.Direction.INPUT
        sound.pull = (
            digitalio.Pull.DOWN if sound_cfg.active_high else digitalio.Pull.UP
        )

        self._pins = (vibration, sound)

    # ------------------------------------------------------------------- loop
    def _run(self) -> None:
        if self.simulate:
            self._run_simulation()
            return
        vibration, sound = self._pins
        vib_cfg = self.cfg.sensors.vibration
        sound_cfg = self.cfg.sensors.sound

        window_start = time.monotonic()
        samples = 0
        high_samples = 0
        pulses = 0
        previous = vibration.value
        last_pulse = 0.0

        while not self._stop.is_set():
            now = time.monotonic()

            value = vibration.value
            if value != previous:
                triggered = (not value) if vib_cfg.active_low else bool(value)
                if triggered and (now - last_pulse) * 1000 >= float(vib_cfg.debounce_ms):
                    pulses += 1
                    last_pulse = now
                previous = value

            sound_value = sound.value
            samples += 1
            active = bool(sound_value) if sound_cfg.active_high else not sound_value
            if active:
                high_samples += 1

            if now - window_start >= 1.0:
                self._process_window(pulses, high_samples, samples, now)
                window_start = now
                samples = 0
                high_samples = 0
                pulses = 0

            self._stop.wait(0.005)

    def _process_window(
        self, pulses: int, high_samples: int, samples: int, now: float
    ) -> None:
        vib_cfg = self.cfg.sensors.vibration
        if pulses >= int(vib_cfg.threshold):
            self._vib_windows += 1
        else:
            self._vib_windows = 0
        if (
            self._vib_windows >= int(vib_cfg.windows)
            and self._vib_cooldown.allow("vibration", now=now)
        ):
            self._vib_windows = 0
            self._emit("vibration", float(pulses))

        sound_cfg = self.cfg.sensors.sound
        ratio = (high_samples / samples) if samples else 0.0
        if ratio >= float(sound_cfg.ratio_threshold):
            self._sound_windows += 1
        else:
            self._sound_windows = 0
        if (
            self._sound_windows >= int(sound_cfg.windows)
            and self._sound_cooldown.allow("sound", now=now)
        ):
            self._sound_windows = 0
            self._emit("sound", ratio)

    def _run_simulation(self) -> None:
        interval = max(3.0, float(self.cfg.sensors.simulate_interval_s))
        next_at = time.monotonic() + 3.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_at:
                self._emit("vibration", 14.0)
                self._emit("sound", 0.62)
                next_at = now + interval
            self._stop.wait(0.2)

    def _emit(self, kind: str, value: float) -> None:
        event = SensorEvent(kind=kind, value=value, ts=time.time())
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self.log(f"[sensors] queue full, dropping {kind} event")
