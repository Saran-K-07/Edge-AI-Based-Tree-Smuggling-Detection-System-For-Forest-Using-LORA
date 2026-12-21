"""Vibration and sound sensing on the Raspberry Pi edge node.

- Vibration: SW-420. Either the bare 2-pin switch (wired to GND with a pull-up)
  or the common LM393 module (VCC/GND/DO, sensitivity potentiometer). The node
  counts edges and also measures how much of each second the output is active,
  so both wiring styles trigger reliably. A second above threshold for
  consecutive windows fires an event.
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


def vibration_window_active(
    pulses: int,
    active_ratio: float,
    pulse_threshold: int,
    active_ratio_threshold: float,
) -> bool:
    """True when a one-second window shows vibration evidence.

    Covers both sensor styles:
    - bare SW-420 switch: many short pulses
    - LM393 module: DO held active while vibration continues
    """
    return pulses >= pulse_threshold or active_ratio >= active_ratio_threshold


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
        vib_active_samples = 0
        pulses = 0
        previous = vibration.value
        last_pulse = 0.0

        while not self._stop.is_set():
            now = time.monotonic()

            value = vibration.value
            active_level = (not value) if vib_cfg.active_low else bool(value)
            if value != previous:
                if active_level and (now - last_pulse) * 1000 >= float(vib_cfg.debounce_ms):
                    pulses += 1
                    last_pulse = now
                previous = value
            if active_level:
                vib_active_samples += 1

            sound_value = sound.value
            samples += 1
            active = bool(sound_value) if sound_cfg.active_high else not sound_value
            if active:
                high_samples += 1

            if now - window_start >= 1.0:
                self._process_window(
                    pulses, vib_active_samples, high_samples, samples, now
                )
                window_start = now
                samples = 0
                high_samples = 0
                vib_active_samples = 0
                pulses = 0

            self._stop.wait(0.005)

    def _process_window(
        self,
        pulses: int,
        vib_active_samples: int,
        high_samples: int,
        samples: int,
        now: float,
    ) -> None:
        vib_cfg = self.cfg.sensors.vibration
        sound_cfg = self.cfg.sensors.sound
        vib_ratio = (vib_active_samples / samples) if samples else 0.0
        ratio = (high_samples / samples) if samples else 0.0
        if getattr(self.cfg.sensors, "debug", False):
            self.log(
                f"[sensors] window vib_pulses={pulses} vib_ratio={vib_ratio:.2f} "
                f"sound_ratio={ratio:.2f}"
            )
        if vibration_window_active(
            pulses,
            vib_ratio,
            int(vib_cfg.threshold),
            float(vib_cfg.active_ratio_threshold),
        ):
            self._vib_windows += 1
        else:
            self._vib_windows = 0
        if (
            self._vib_windows >= int(vib_cfg.windows)
            and self._vib_cooldown.allow("vibration", now=now)
        ):
            self._vib_windows = 0
            value = float(pulses) if pulses >= int(vib_cfg.threshold) else vib_ratio
            self._emit("vibration", value)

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
