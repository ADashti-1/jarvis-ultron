"""Real-time Windows hardware telemetry and Intel NPU/GPU/CPU diagnostics."""
from __future__ import annotations

import platform
import subprocess
import time
from typing import Any, Optional

import psutil

from backend.hardware.openvino_engine import openvino_engine


class HardwareDiagnostics:
    """Collects genuine Windows telemetry (CPU, RAM, battery, network, GPU, NPU drivers, OpenVINO)."""

    def __init__(self) -> None:
        self._static_cache: Optional[dict[str, Any]] = None
        self._static_cache_ts: float = 0.0
        self._util_cache: tuple[Optional[float], Optional[float]] = (None, None)
        self._util_cache_ts: float = 0.0

    def _sample_gpu_npu_utilization(self) -> tuple[Optional[float], Optional[float]]:
        """Sample real Windows 11 GPU & NPU utilization (%) via PDH GPU Engine counters (cached 4s).

        Distinguishes Intel Arc GPU (adapter with 3D engine) from Intel AI Boost NPU
        (compute-only adapter with no 3D engine). Never invents numbers if counters are unavailable.
        """
        now = time.time()
        if (now - self._util_cache_ts) < 4.0:
            return self._util_cache

        ps_script = (
            "$samples = (Get-Counter '\\GPU Engine(*)\\Utilization Percentage' -ErrorAction SilentlyContinue).CounterSamples; "
            "if (-not $samples) { 'null'; exit }; "
            "$byLuid = @{}; "
            "foreach ($s in $samples) { "
            "  if ($s.InstanceName -match 'luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+).*engtype_([A-Za-z0-9_]+)') { "
            "    $l = $matches[1]; $t = $matches[2]; "
            "    if (-not $byLuid.ContainsKey($l)) { $byLuid[$l] = @{ has3d=$false; max=0.0 } }; "
            "    if ($t -eq '3D') { $byLuid[$l].has3d = $true }; "
            "    if ($s.CookedValue -gt $byLuid[$l].max) { $byLuid[$l].max = [math]::Round($s.CookedValue, 1) } "
            "  } "
            "}; "
            "$gpu=$null; $npu=$null; "
            "foreach ($k in $byLuid.Keys) { "
            "  if ($byLuid[$k].has3d) { if ($null -eq $gpu -or $byLuid[$k].max -gt $gpu) { $gpu = $byLuid[$k].max } } "
            "  else { if ($null -eq $npu -or $byLuid[$k].max -gt $npu) { $npu = $byLuid[$k].max } } "
            "}; "
            "@{ gpu=$gpu; npu=$npu } | ConvertTo-Json -Compress"
        )
        data = self._run_ps_json(ps_script, timeout=2.0)
        if isinstance(data, dict):
            gpu_pct = float(data["gpu"]) if data.get("gpu") is not None else None
            npu_pct = float(data["npu"]) if data.get("npu") is not None else None
            self._util_cache = (gpu_pct, npu_pct)
        self._util_cache_ts = now
        return self._util_cache

    def _run_ps_json(self, script: str, timeout: float = 2.5) -> Any:
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                import json
                return json.loads(proc.stdout)
        except Exception:
            pass
        return None

    def get_windows_hardware_inventory(self, force_refresh: bool = False) -> dict[str, Any]:
        """Query Windows for CPU, GPU, and Intel AI Boost NPU driver details (cached 60s)."""
        now = time.time()
        if self._static_cache and not force_refresh and (now - self._static_cache_ts) < 60.0:
            return self._static_cache

        cpu_name = platform.processor() or "Unknown CPU"
        gpus: list[dict[str, Any]] = []
        npu_devices: list[dict[str, Any]] = []

        # Query CPU
        cpu_data = self._run_ps_json(
            "Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed | ConvertTo-Json -Compress"
        )
        if isinstance(cpu_data, list) and cpu_data:
            cpu_data = cpu_data[0]
        if isinstance(cpu_data, dict) and cpu_data.get("Name"):
            cpu_name = str(cpu_data["Name"]).strip()

        # Query GPU
        gpu_data = self._run_ps_json(
            "Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion, AdapterRAM, Status | ConvertTo-Json -Compress"
        )
        if isinstance(gpu_data, dict):
            gpu_data = [gpu_data]
        if isinstance(gpu_data, list):
            for g in gpu_data:
                if isinstance(g, dict):
                    gpus.append(
                        {
                            "name": g.get("Name", "Unknown GPU"),
                            "driver_version": g.get("DriverVersion", "Unknown"),
                            "status": g.get("Status", "Unknown"),
                        }
                    )

        # Query Intel AI Boost NPU driver via PnP devices
        npu_data = self._run_ps_json(
            "Get-PnpDevice | Where-Object { $_.FriendlyName -match 'NPU|AI Boost|Neural|VPU' } | Select-Object FriendlyName, Status, Class, InstanceId | ConvertTo-Json -Compress"
        )
        if isinstance(npu_data, dict):
            npu_data = [npu_data]
        if isinstance(npu_data, list):
            for n in npu_data:
                if isinstance(n, dict):
                    npu_devices.append(
                        {
                            "name": n.get("FriendlyName", "Unknown NPU"),
                            "status": n.get("Status", "Unknown"),
                            "class": n.get("Class", ""),
                            "instance_id": n.get("InstanceId", ""),
                        }
                    )

        self._static_cache = {
            "os": f"{platform.system()} {platform.release()} ({platform.version()})",
            "architecture": platform.machine(),
            "cpu_name": cpu_name,
            "physical_cores": psutil.cpu_count(logical=False) or 0,
            "logical_cores": psutil.cpu_count(logical=True) or 0,
            "total_ram_gb": round(psutil.virtual_memory().total / (1024**3), 2),
            "gpus": gpus,
            "npu_drivers": npu_devices,
            "npu_driver_detected": len(npu_devices) > 0,
        }
        self._static_cache_ts = now
        return self._static_cache

    def get_live_telemetry(self) -> dict[str, Any]:
        """Fast real-time telemetry snapshot suitable for 2-second WebSocket updates."""
        vm = psutil.virtual_memory()
        cpu_pct = psutil.cpu_percent(interval=None)
        cpu_freq = psutil.cpu_freq()

        # Battery
        batt = psutil.sensors_battery()
        battery_info = (
            {
                "percent": round(batt.percent, 1),
                "plugged_in": bool(batt.power_plugged),
                "secs_left": batt.secsleft if batt.secsleft not in (-1, -2) else None,
            }
            if batt
            else {"percent": None, "plugged_in": True, "secs_left": None}
        )

        # Network connectivity check (local interface stats, zero external calls)
        net_stats = psutil.net_if_stats()
        active_ifaces = [
            name for name, st in net_stats.items() if st.isup and "loopback" not in name.lower()
        ]
        net_io = psutil.net_io_counters()

        # Top active user processes
        top_procs: list[dict[str, Any]] = []
        try:
            procs = []
            for p in psutil.process_iter(["pid", "name", "memory_percent"]):
                info = p.info
                if info.get("name") and (info.get("memory_percent") or 0) > 0.3:
                    procs.append(info)
            procs.sort(key=lambda x: x.get("memory_percent") or 0, reverse=True)
            top_procs = [
                {
                    "pid": p["pid"],
                    "name": p["name"],
                    "memory_percent": round(float(p["memory_percent"] or 0), 1),
                }
                for p in procs[:8]
            ]
        except Exception:
            pass

        ov_status = openvino_engine.get_status()
        gpu_pct, npu_pct = self._sample_gpu_npu_utilization()

        return {
            "timestamp": time.time(),
            "cpu": {
                "percent": round(cpu_pct, 1),
                "freq_mhz": round(cpu_freq.current, 0) if cpu_freq else None,
                "cores": psutil.cpu_count(logical=True) or 0,
            },
            "ram": {
                "percent": round(vm.percent, 1),
                "used_gb": round(vm.used / (1024**3), 2),
                "total_gb": round(vm.total / (1024**3), 2),
                "available_gb": round(vm.available / (1024**3), 2),
            },
            "gpu": {
                "openvino_available": ov_status["gpu_available"],
                "devices": [d["full_name"] for d in ov_status["devices"] if d["device_type"] == "GPU"],
                "percent": gpu_pct,
            },
            "npu": {
                "openvino_available": ov_status["npu_available"],
                "devices": [d["full_name"] for d in ov_status["devices"] if d["device_type"] == "NPU"],
                "active_inference_device": ov_status["last_inference_device"],
                "last_latency_ms": ov_status["last_inference_latency_ms"],
                "percent": npu_pct,
                "note": "NPU runs OpenVINO workloads; Ollama uses CPU/GPU" if (npu_pct == 0 or npu_pct is None) else "",
            },
            "battery": battery_info,
            "network": {
                "connected": len(active_ifaces) > 0,
                "active_interfaces": active_ifaces[:4],
                "bytes_sent_mb": round(net_io.bytes_sent / (1024**2), 2) if net_io else 0,
                "bytes_recv_mb": round(net_io.bytes_recv / (1024**2), 2) if net_io else 0,
            },
            "top_processes": top_procs,
        }

    def get_full_diagnostics(self, force_refresh: bool = False) -> dict[str, Any]:
        if force_refresh:
            openvino_engine.refresh_devices()
        return {
            "inventory": self.get_windows_hardware_inventory(force_refresh=force_refresh),
            "telemetry": self.get_live_telemetry(),
            "openvino": openvino_engine.get_status(),
        }


hardware_diagnostics = HardwareDiagnostics()
