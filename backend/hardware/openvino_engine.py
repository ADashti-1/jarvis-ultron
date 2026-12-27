"""Intel OpenVINO device manager, inference runner, and honest fallback tracker.

Target hardware: Samsung Galaxy Book5 Pro 16" (Intel Core Ultra 7 258V, Intel Arc 140V GPU, Intel AI Boost NPU).
CRITICAL RULE: Never claim NPU acceleration when a workload is actually running on CPU or GPU.
Always query OpenVINO's compiled_model execution device property and report the real execution device.

Stability guarantees for Intel AI Boost NPU:
- Thread-safe RLock around all ov.Core() device discovery, compilation, and NPU inference calls.
- Persistent CACHE_DIR under data/openvino_cache to eliminate flaky cold NPU recompilations.
- Compiled probe model caching + automatic ov.Core() re-initialisation recovery after Windows sleep/wake.
- Persists user's preferred_device in SQLite memory_store across restarts.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np

from backend.config import DATA_DIR, settings
from backend.memory.store import memory_store

try:
    import openvino as ov
    OPENVINO_AVAILABLE = True
    OPENVINO_VERSION = getattr(ov, "__version__", "unknown")
except Exception:
    ov = None  # type: ignore
    OPENVINO_AVAILABLE = False
    OPENVINO_VERSION = None

try:
    import openvino_genai as _ov_genai  # noqa: F401
    OPENVINO_GENAI_AVAILABLE = True
except Exception:
    OPENVINO_GENAI_AVAILABLE = False

try:
    import onnxruntime as ort
    ONNXRUNTIME_AVAILABLE = True
    ONNXRUNTIME_VERSION = getattr(ort, "__version__", "unknown")
    ONNX_PROVIDERS = list(ort.get_available_providers())
except Exception:
    ort = None  # type: ignore
    ONNXRUNTIME_AVAILABLE = False
    ONNXRUNTIME_VERSION = None
    ONNX_PROVIDERS = []


@dataclass
class DeviceInfo:
    id: str
    full_name: str
    device_type: str  # NPU | GPU | CPU | OTHER
    available: bool
    properties: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "full_name": self.full_name,
            "device_type": self.device_type,
            "available": self.available,
            "properties": self.properties,
        }


class OpenVINOEngine:
    """Manages real OpenVINO device detection, preferred device selection, benchmarking, and fallback."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.cache_dir: Path = DATA_DIR / "openvino_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        saved_pref = memory_store.get_setting("openvino_preferred_device", settings.openvino_preferred_device)
        self.preferred_device: str = str(saved_pref or settings.openvino_preferred_device).strip().upper()
        self.core: Any = None
        self.devices: list[DeviceInfo] = []
        self._compiled_probes: dict[str, tuple[Any, str, float]] = {}
        self.last_inference_device: str = "CPU"
        self.last_inference_latency_ms: Optional[float] = None
        self.last_benchmark: Optional[dict[str, Any]] = None
        self.last_npu_error: str = ""
        self._init_core()

    def _init_core(self) -> None:
        with self._lock:
            if not OPENVINO_AVAILABLE or ov is None:
                self.devices = []
                return
            try:
                self.core = ov.Core()
                try:
                    self.core.set_property({"CACHE_DIR": str(self.cache_dir)})
                except Exception:
                    pass
                self._compiled_probes.clear()
                self.refresh_devices()
            except Exception as exc:
                self.last_npu_error = str(exc)
                self.core = None
                self.devices = []

    def recover_npu_core(self) -> bool:
        """Re-initialise OpenVINO Core (recovers from Windows sleep/wake or transient NPU driver resets)."""
        with self._lock:
            self._init_core()
            return self.has_npu()

    def refresh_devices(self) -> list[DeviceInfo]:
        """Query OpenVINO Core for actual available hardware devices (NPU, GPU, CPU)."""
        with self._lock:
            if not self.core:
                return []
            found: list[DeviceInfo] = []
            try:
                raw_devices = list(self.core.available_devices)
            except Exception:
                raw_devices = []

            for dev_id in raw_devices:
                try:
                    full_name = str(self.core.get_property(dev_id, "FULL_DEVICE_NAME"))
                except Exception:
                    full_name = dev_id

                if dev_id.upper().startswith("NPU"):
                    dtype = "NPU"
                elif dev_id.upper().startswith("GPU"):
                    dtype = "GPU"
                elif dev_id.upper().startswith("CPU"):
                    dtype = "CPU"
                else:
                    dtype = "OTHER"

                props: dict[str, Any] = {}
                for prop_name in ("OPTIMIZATION_CAPABILITIES", "DEVICE_ARCHITECTURE", "RANGE_FOR_ASYNC_INFER_REQUESTS"):
                    try:
                        val = self.core.get_property(dev_id, prop_name)
                        props[prop_name] = list(val) if isinstance(val, (list, tuple, set)) else str(val)
                    except Exception:
                        pass

                found.append(
                    DeviceInfo(
                        id=dev_id,
                        full_name=full_name,
                        device_type=dtype,
                        available=True,
                        properties=props,
                    )
                )
            self.devices = found
            return found

    def available_device_ids(self) -> list[str]:
        return [d.id for d in self.devices]

    def has_npu(self) -> bool:
        return any(d.device_type == "NPU" for d in self.devices)

    def has_gpu(self) -> bool:
        return any(d.device_type == "GPU" for d in self.devices)

    def set_preferred_device(self, device: str) -> str:
        with self._lock:
            device_up = device.strip().upper()
            valid = {"AUTO", "CPU", "GPU", "NPU"} | {d.id.upper() for d in self.devices}
            if device_up not in valid:
                raise ValueError(f"Unsupported device '{device}'. Valid options: {sorted(valid)}")
            self.preferred_device = device_up
            memory_store.set_setting("openvino_preferred_device", device_up)
            return self.preferred_device

    def resolve_execution_order(self, requested: Optional[str] = None) -> list[str]:
        """Return ordered fallback chain of OpenVINO device IDs."""
        target = (requested or self.preferred_device).upper()
        avail = self.available_device_ids()
        if not avail:
            return ["CPU"]

        if target == "AUTO":
            order = []
            for prefix in ("NPU", "GPU", "CPU"):
                order.extend([d for d in avail if d.upper().startswith(prefix)])
            return order or ["CPU"]

        exact = [d for d in avail if d.upper() == target or d.upper().startswith(target)]
        fallbacks = [d for d in avail if d not in exact]
        fallbacks.sort(key=lambda x: (0 if x.startswith("GPU") else 1 if x.startswith("CPU") else 2))
        return (exact + fallbacks) or ["CPU"]

    def _compile_or_get_probe(self, dev: str) -> tuple[Any, str, float]:
        """Return cached compiled probe model for `dev`, compiling once with NPU-safe static shapes."""
        if dev in self._compiled_probes:
            return self._compiled_probes[dev]

        param_a = ov.opset13.parameter([1, 256], np.float32, name="input")
        weights = ov.opset13.constant(
            np.random.default_rng(42).standard_normal((256, 256)).astype(np.float32)
        )
        matmul = ov.opset13.matmul(param_a, weights, False, False)
        relu = ov.opset13.relu(matmul)
        model = ov.Model([relu], [param_a], "jarvis_hw_probe")

        t_compile = time.perf_counter()
        compile_cfg: dict[str, Any] = {}
        if dev.upper().startswith("NPU"):
            compile_cfg["PERFORMANCE_HINT"] = "LATENCY"
        compiled = self.core.compile_model(model, dev, compile_cfg) if compile_cfg else self.core.compile_model(model, dev)
        compile_ms = (time.perf_counter() - t_compile) * 1000.0

        try:
            exec_devs = compiled.get_property("EXECUTION_DEVICES")
            actual_dev = ",".join(exec_devs) if isinstance(exec_devs, (list, tuple)) else str(exec_devs)
        except Exception:
            actual_dev = dev

        self._compiled_probes[dev] = (compiled, actual_dev, compile_ms)
        return compiled, actual_dev, compile_ms

    def run_synthetic_benchmark(self, requested_device: Optional[str] = None) -> dict[str, Any]:
        """Compile and run a real small OpenVINO matrix-op model on the target device (with honest fallback).

        Thread-safe and self-healing: if the Intel NPU driver resets after sleep/wake,
        automatically re-initialises ov.Core() and retries once before falling back.
        """
        if not OPENVINO_AVAILABLE or not self.core or ov is None:
            return {
                "supported": False,
                "reason": "OpenVINO Python package is not installed in the active environment.",
                "requested_device": requested_device or self.preferred_device,
                "actual_device": "CPU (NumPy fallback)",
                "latency_ms": None,
                "fallback_used": True,
            }

        with self._lock:
            order = self.resolve_execution_order(requested_device)
            requested_label = (requested_device or self.preferred_device).upper()
            errors: dict[str, str] = {}

            for dev in order:
                for attempt in range(2):
                    try:
                        compiled, actual_dev, compile_ms = self._compile_or_get_probe(dev)
                        infer_req = compiled.create_infer_request()
                        sample = np.ones((1, 256), dtype=np.float32)

                        infer_req.infer({"input": sample})
                        t0 = time.perf_counter()
                        for _ in range(10):
                            infer_req.infer({"input": sample})
                        avg_ms = ((time.perf_counter() - t0) * 1000.0) / 10.0

                        fallback_used = (
                            requested_label not in ("AUTO", actual_dev.upper())
                            and not actual_dev.upper().startswith(requested_label)
                        )
                        self.last_inference_device = actual_dev
                        self.last_inference_latency_ms = round(avg_ms, 3)
                        if dev.upper().startswith("NPU"):
                            self.last_npu_error = ""

                        result = {
                            "supported": True,
                            "requested_device": requested_label,
                            "actual_device": actual_dev,
                            "fallback_used": fallback_used,
                            "compile_ms": round(compile_ms, 2),
                            "latency_ms": round(avg_ms, 3),
                            "errors_before_fallback": errors,
                        }
                        self.last_benchmark = result
                        return result
                    except Exception as exc:
                        self._compiled_probes.pop(dev, None)
                        if dev.upper().startswith("NPU") and attempt == 0:
                            self.last_npu_error = str(exc)
                            self._init_core()
                            continue
                        errors[dev] = str(exc)
                        if dev.upper().startswith("NPU"):
                            self.last_npu_error = str(exc)
                        break

            return {
                "supported": False,
                "requested_device": requested_label,
                "actual_device": "NONE",
                "fallback_used": True,
                "latency_ms": None,
                "errors_before_fallback": errors,
            }

    def get_status(self) -> dict[str, Any]:
        models_dir = Path(settings.openvino_models_dir)
        local_models = (
            [d.name for d in models_dir.iterdir() if d.is_dir() and (d / "openvino_model.xml").exists()]
            if models_dir.exists()
            else []
        )
        return {
            "openvino_installed": OPENVINO_AVAILABLE,
            "openvino_version": OPENVINO_VERSION,
            "openvino_genai_installed": OPENVINO_GENAI_AVAILABLE,
            "onnxruntime_installed": ONNXRUNTIME_AVAILABLE,
            "onnxruntime_version": ONNXRUNTIME_VERSION,
            "onnx_execution_providers": ONNX_PROVIDERS,
            "preferred_device": self.preferred_device,
            "cache_dir": str(self.cache_dir),
            "devices": [d.to_dict() for d in self.devices],
            "npu_available": self.has_npu(),
            "gpu_available": self.has_gpu(),
            "local_npu_models": local_models,
            "local_npu_models_dir": str(models_dir),
            "last_inference_device": self.last_inference_device,
            "last_inference_latency_ms": self.last_inference_latency_ms,
            "last_npu_error": self.last_npu_error,
            "last_benchmark": self.last_benchmark,
        }


openvino_engine = OpenVINOEngine()
