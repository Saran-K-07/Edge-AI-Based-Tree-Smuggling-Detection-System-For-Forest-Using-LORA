"""TFLite image classifier for chainsaw / logging activity.

The exported model is expected to take 0-255 RGB input (preprocessing baked in
as a Rescaling layer) and output softmax probabilities. The loader also handles
int8 quantized models by reading the tensor quantization parameters.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .config import resolve


@dataclass
class Prediction:
    label: str
    score: float
    probs: dict[str, float]


class Detector:
    def __init__(self, cfg, logger: Callable = print):
        self.cfg = cfg
        self.log = logger
        self.model_path = resolve(cfg.detector.model_path)
        self.labels_path = resolve(cfg.detector.labels_path)
        self.size = int(cfg.detector.input_size)
        self._interpreter = None
        self._input = None
        self._output = None
        self._labels: list[str] = []
        self._load()

    @property
    def available(self) -> bool:
        return self._interpreter is not None

    def _load(self) -> None:
        if not self.model_path.exists():
            self.log(
                f"[detector] model not found at {self.model_path}; "
                "running motion-only (train/export a model first)"
            )
            return
        if not self.labels_path.exists():
            self.log(f"[detector] labels file missing at {self.labels_path}")
            return

        interpreter_cls = self._interpreter_class()
        if interpreter_cls is None:
            self.log("[detector] no TFLite runtime installed; motion-only mode")
            return

        self._labels = [
            line.strip()
            for line in self.labels_path.read_text().splitlines()
            if line.strip()
        ]
        interpreter = interpreter_cls(model_path=str(self.model_path), num_threads=3)
        interpreter.allocate_tensors()
        self._input = interpreter.get_input_details()[0]
        self._output = interpreter.get_output_details()[0]
        self._interpreter = interpreter

        # Warm up so the first real trigger is not slowed by lazy allocation.
        dummy = np.zeros((1, self.size, self.size, 3), dtype=self._input["dtype"])
        interpreter.set_tensor(self._input["index"], dummy)
        interpreter.invoke()
        self.log(
            f"[detector] loaded {self.model_path.name} "
            f"input={self._input['shape'].tolist()} dtype={self._input['dtype'].__name__} "
            f"classes={self._labels}"
        )

    @staticmethod
    def _interpreter_class():
        try:
            from tflite_runtime.interpreter import Interpreter

            return Interpreter
        except ImportError:
            pass
        try:
            from ai_edge_litert.interpreter import Interpreter

            return Interpreter
        except ImportError:
            pass
        try:
            from tensorflow.lite import Interpreter

            return Interpreter
        except ImportError:
            return None

    def classify(self, frame_bgr: np.ndarray) -> Prediction | None:
        if self._interpreter is None:
            return None
        img = cv2.resize(frame_bgr, (self.size, self.size), interpolation=cv2.INTER_AREA)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

        dtype = self._input["dtype"]
        if dtype == np.uint8:
            tensor = img.astype(np.uint8)[None, ...]
        elif dtype == np.int8:
            scale, zero = self._input["quantization"]
            quantized = np.round(img.astype(np.float32) / scale + zero)
            tensor = np.clip(quantized, -128, 127).astype(np.int8)[None, ...]
        else:
            tensor = img.astype(np.float32)[None, ...]

        self._interpreter.set_tensor(self._input["index"], tensor)
        self._interpreter.invoke()
        output = self._interpreter.get_tensor(self._output["index"])[0].astype(np.float32)

        out_dtype = self._output["dtype"]
        if out_dtype in (np.int8, np.uint8):
            scale, zero = self._output["quantization"]
            output = (output - zero) * scale

        if output.size == 0:
            return None
        if output.size != len(self._labels) and self._labels:
            self.log(
                f"[detector] label count {len(self._labels)} != output {output.size}; "
                "check labels.txt"
            )
        probs = {
            self._labels[i] if i < len(self._labels) else f"class_{i}": float(score)
            for i, score in enumerate(output)
        }
        best_index = int(np.argmax(output))
        best_label = (
            self._labels[best_index]
            if best_index < len(self._labels)
            else f"class_{best_index}"
        )
        return Prediction(
            label=best_label,
            score=float(np.clip(output[best_index], 0.0, 1.0)),
            probs=probs,
        )
