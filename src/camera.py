"""USB camera capture with a cheap motion gate.

The Pi 3B cannot run a vision model on every frame, so a background thread
captures at a modest rate and computes a downscaled frame difference. The
gateway only invokes the classifier when motion or a vibration trigger occurs.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import cv2
import numpy as np


class Camera:
    def __init__(self, cfg, simulate: bool = False, logger: Callable = print):
        self.cfg = cfg
        self.log = logger
        self.simulate = simulate
        self._cap: cv2.VideoCapture | None = None
        self._frame: np.ndarray | None = None
        self._motion = 0.0
        self._frame_ts = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._prev_small: np.ndarray | None = None

    def start(self) -> None:
        if not self.simulate:
            self._cap = cv2.VideoCapture(int(self.cfg.camera.index))
            if not self._cap.isOpened():
                self.log("[camera] cannot open camera, falling back to synthetic frames")
                self._cap = None
                self.simulate = True
            else:
                self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(self.cfg.camera.width))
                self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(self.cfg.camera.height))
        if self.simulate:
            self.log("[camera] SIMULATION mode - synthetic frames")
        self._thread = threading.Thread(target=self._run, name="camera", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self._cap is not None:
            self._cap.release()

    def read(self) -> np.ndarray | None:
        with self._lock:
            if self._frame is None:
                return None
            return self._frame.copy()

    @property
    def motion(self) -> float:
        with self._lock:
            return self._motion

    @property
    def age(self) -> float:
        with self._lock:
            return time.monotonic() - self._frame_ts

    def _run(self) -> None:
        interval = 1.0 / max(1, int(self.cfg.camera.fps))
        while not self._stop.is_set():
            frame = self._grab()
            if frame is None:
                self._stop.wait(0.5)
                continue
            frame = self._rotate(frame)
            score = self._motion_score(frame)
            with self._lock:
                self._frame = frame
                self._motion = score
                self._frame_ts = time.monotonic()
            self._stop.wait(interval)

    def _grab(self) -> np.ndarray | None:
        if self._cap is not None:
            ok, frame = self._cap.read()
            return frame if ok else None
        return self._synthetic_frame()

    def _synthetic_frame(self) -> np.ndarray:
        width, height = int(self.cfg.camera.width), int(self.cfg.camera.height)
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:] = (40, 70, 45)
        # A slowly moving bright object gives the motion gate something to see.
        x = int((time.monotonic() * 35) % max(1, width - 80))
        cv2.rectangle(frame, (x, int(height * 0.35)), (x + 70, int(height * 0.8)), (200, 190, 170), -1)
        return frame

    def _rotate(self, frame: np.ndarray) -> np.ndarray:
        rotation = int(self.cfg.camera.rotation)
        if rotation == 90:
            return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        if rotation == 180:
            return cv2.rotate(frame, cv2.ROTATE_180)
        if rotation == 270:
            return cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
        return frame

    def _motion_score(self, frame: np.ndarray) -> float:
        small = cv2.resize(frame, (64, 64), interpolation=cv2.INTER_AREA)
        small = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        if self._prev_small is None:
            self._prev_small = small
            return 0.0
        diff = cv2.absdiff(small, self._prev_small)
        self._prev_small = small
        return float(np.mean(diff))
