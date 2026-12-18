"""Détection du matériel et choix de la taille de lot."""

from __future__ import annotations

import os
import platform
import shutil
from dataclasses import asdict, dataclass

import torch

GIB = 1024**3


@dataclass
class Hardware:
    device: str                 # "cuda", "cpu"
    name: str
    vram_gib: float             # 0 sur CPU
    bf16: bool
    wsl: bool
    cpu_threads: int
    disk_free_gib: float

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class BatchPlan:
    micro_batch: int            # séquences par passe avant/arrière
    accumulation: int           # passes avant un opt.step()
    gradient_checkpointing: bool
    amp_dtype: str | None       # "bfloat16", "float16" ou None

    @property
    def batch_size_per_step(self) -> int:
        return self.micro_batch * self.accumulation


def is_wsl() -> bool:
    if platform.system() != "Linux":
        return False
    try:
        with open("/proc/version", encoding="utf-8") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def detect(data_dir: str = ".") -> Hardware:
    disk = shutil.disk_usage(data_dir if os.path.exists(data_dir) else ".")
    common = dict(wsl=is_wsl(), cpu_threads=os.cpu_count() or 1, disk_free_gib=round(disk.free / GIB, 1))
    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        return Hardware(
            device="cuda",
            name=props.name,
            vram_gib=round(props.total_memory / GIB, 1),
            bf16=torch.cuda.is_bf16_supported(),
            **common,
        )
    return Hardware(device="cpu", name=platform.processor() or "CPU", vram_gib=0.0, bf16=False, **common)


# Pour le gabarit 336M, contexte 512, poids et gradients en fp32 sur le GPU,
# état d'Adam déporté en RAM (offload_optimizer). Valeurs prudentes, à affiner
# avec les retours de la phase 0 sur de vraies cartes.
_PLANS_336M = [
    # (VRAM minimale en Gio, micro_batch, gradient_checkpointing)
    (20, 16, False),
    (12, 8, False),
    (8, 8, True),
    (6, 4, True),
]
MIN_VRAM_GIB = 6
TARGET_STEP = 32  # séquences visées par opt.step(), pour ne pas surcharger la DHT


def plan_batch(hw: Hardware, preset: str, vram_limit_gib: float | None = None) -> BatchPlan:
    if hw.device == "cpu":
        micro = 8 if preset == "debug" else 1
        return BatchPlan(micro, max(1, TARGET_STEP // micro // 4), preset != "debug", None)

    vram = min(hw.vram_gib, vram_limit_gib) if vram_limit_gib else hw.vram_gib
    amp = "bfloat16" if hw.bf16 else "float16"
    if preset == "debug":
        return BatchPlan(16, 2, False, amp)
    for min_vram, micro, ckpt in _PLANS_336M:
        if vram >= min_vram:
            return BatchPlan(micro, max(1, TARGET_STEP // micro), ckpt, amp)
    # Sous 6 Gio on tente quand même au plus petit, l'app aura prévenu l'utilisateur.
    return BatchPlan(2, TARGET_STEP // 2, True, amp)
