"""Lecture de run.toml."""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class RunSection:
    id: str
    initial_peers: list[str] = field(default_factory=list)


@dataclass
class ModelSection:
    preset: str = "336m"
    tokenizer: str = "SparksLyse-Community/SparksLyse-336M-Instruct"
    tokenizer_subfolder: str = "tokenizer"


@dataclass
class DataSection:
    dataset: str = "wikimedia/wikipedia"
    subsets: list[str] = field(default_factory=lambda: ["20231101.fr", "20231101.en"])
    seq_len: int = 512


@dataclass
class OptimSection:
    target_batch_size: int = 4096
    lr: float = 3e-4
    min_lr_ratio: float = 0.02
    adam_betas: list[float] = field(default_factory=lambda: [0.9, 0.95])
    max_grad_norm: float = 1.0
    weight_decay: float = 0.1
    warmup_epochs: int = 50
    total_epochs: int = 2400
    matchmaking_time: float = 15.0
    averaging_timeout: float = 120.0


@dataclass
class CheckpointSection:
    local_every: int = 10
    keep_local: int = 2


@dataclass
class GardienSection:
    save_every: int = 5
    keep: int = 5
    hub_repo: str = ""
    push_every_minutes: float = 60
    # Ne garder que la dernière révision sur le Hub : chaque envoi pèse environ 5,5 Go
    hub_squash: bool = True
    status_port: int = 8080


@dataclass
class RunConfig:
    run: RunSection
    model: ModelSection
    data: DataSection
    optim: OptimSection
    checkpoint: CheckpointSection
    gardien: GardienSection

    def fingerprint(self) -> str:
        """Empreinte des réglages qui doivent être identiques chez tous les pairs.

        initial_peers et les intervalles de sauvegarde n'en font pas partie : on peut
        les changer sans casser la compatibilité d'un checkpoint.
        """
        shared = {
            "run_id": self.run.id,
            "model": asdict(self.model),
            "seq_len": self.data.seq_len,
            "optim": asdict(self.optim),
        }
        blob = json.dumps(shared, sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:16]


def load(path: str | Path) -> RunConfig:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    return RunConfig(
        run=RunSection(**raw["run"]),
        model=ModelSection(**raw.get("model", {})),
        data=DataSection(**raw.get("data", {})),
        optim=OptimSection(**raw.get("optim", {})),
        checkpoint=CheckpointSection(**raw.get("checkpoint", {})),
        gardien=GardienSection(**raw.get("gardien", {})),
    )
