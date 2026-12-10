"""RAM, VRAM, and disk telemetry helpers to enforce hardware budgets."""
from __future__ import annotations

import gc
import os
import shutil
from pathlib import Path
from typing import Any

import psutil


class MemoryTracker:
    """Track process RSS peak RAM and optional CUDA peak VRAM across a stage."""

    def __init__(self) -> None:
        self._proc = psutil.Process(os.getpid())
        self.start_rss_gb = self.current_rss_gb()
        self.peak_rss_gb = self.start_rss_gb
        self.peak_vram_gb = 0.0
        self._reset_cuda_peak()

    def _reset_cuda_peak(self) -> None:
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.reset_peak_memory_stats()
        except (ImportError, RuntimeError):
            pass

    def current_rss_gb(self) -> float:
        return self._proc.memory_info().rss / (1024**3)

    def sample(self) -> dict[str, float]:
        rss = self.current_rss_gb()
        self.peak_rss_gb = max(self.peak_rss_gb, rss)
        vram = 0.0
        try:
            import torch

            if torch.cuda.is_available():
                vram = torch.cuda.max_memory_allocated() / (1024**3)
                self.peak_vram_gb = max(self.peak_vram_gb, vram)
        except (ImportError, RuntimeError):
            pass
        return {"rss_gb": rss, "peak_rss_gb": self.peak_rss_gb, "peak_vram_gb": self.peak_vram_gb}


def release_memory() -> None:
    """Force garbage collection and empty CUDA cache between datasets/stages."""
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except (ImportError, RuntimeError):
        pass


def dir_size_gb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return total / (1024**3)


def disk_free_gb(path: Path) -> float:
    target = path if path.exists() else path.parent
    return shutil.disk_usage(target).free / (1024**3)


def hardware_summary(repo_root: Path) -> dict[str, Any]:
    gpu_name = "CPU"
    cuda_ok = False
    try:
        import torch

        cuda_ok = torch.cuda.is_available()
        if cuda_ok:
            gpu_name = torch.cuda.get_device_name(0)
    except (ImportError, RuntimeError):
        pass
    return {
        "cuda_available": cuda_ok,
        "device_name": gpu_name,
        "free_disk_gb": round(disk_free_gb(repo_root), 2),
        "cache_gb": round(dir_size_gb(repo_root / "cache"), 3),
        "models_gb": round(dir_size_gb(repo_root / "models"), 3),
    }
