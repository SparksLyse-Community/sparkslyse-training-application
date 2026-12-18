"""Checkpoints sur disque, partagés par le worker et le gardien.

Un checkpoint, c'est deux fichiers :
    ckpt-000120.pt    poids du modèle, état de l'optimiseur, époque, empreinte du run
    ckpt-000120.json  résumé lisible par l'app (époque, date, loss, taille)

On écrit dans un fichier temporaire puis os.replace : une coupure de courant en
pleine écriture laisse l'ancien checkpoint intact, jamais un fichier à moitié écrit.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import torch

NAME = re.compile(r"^ckpt-(\d{6,})\.pt$")


@dataclass
class CheckpointInfo:
    path: str
    epoch: int
    saved_at: float
    size_bytes: int
    loss: float | None = None
    fingerprint: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _atomic_write(path: Path, write) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        write(f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save(
    directory: str | Path,
    *,
    epoch: int,
    model_state: dict,
    optimizer_state: dict | None,
    fingerprint: str,
    loss: float | None = None,
    keep: int = 2,
) -> CheckpointInfo:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    pt = directory / f"ckpt-{epoch:06d}.pt"
    payload = {
        "epoch": epoch,
        "fingerprint": fingerprint,
        "model": model_state,
        "optimizer": optimizer_state,
        "saved_at": time.time(),
    }
    _atomic_write(pt, lambda f: torch.save(payload, f))
    info = CheckpointInfo(
        path=str(pt),
        epoch=epoch,
        saved_at=payload["saved_at"],
        size_bytes=pt.stat().st_size,
        loss=loss,
        fingerprint=fingerprint,
    )
    _atomic_write(pt.with_suffix(".json"), lambda f: f.write(json.dumps(info.as_dict()).encode()))
    rotate(directory, keep)
    return info


def list_checkpoints(directory: str | Path) -> list[CheckpointInfo]:
    """Checkpoints du dossier, du plus récent au plus ancien."""
    directory = Path(directory)
    if not directory.is_dir():
        return []
    found = []
    for pt in directory.iterdir():
        m = NAME.match(pt.name)
        if not m:
            continue
        meta = {}
        try:
            meta = json.loads(pt.with_suffix(".json").read_text())
        except (OSError, json.JSONDecodeError):
            pass
        stat = pt.stat()
        found.append(
            CheckpointInfo(
                path=str(pt),
                epoch=int(m.group(1)),
                saved_at=meta.get("saved_at", stat.st_mtime),
                size_bytes=stat.st_size,
                loss=meta.get("loss"),
                fingerprint=meta.get("fingerprint"),
            )
        )
    return sorted(found, key=lambda c: c.epoch, reverse=True)


def rotate(directory: str | Path, keep: int) -> None:
    for old in list_checkpoints(directory)[keep:]:
        for path in (Path(old.path), Path(old.path).with_suffix(".json")):
            path.unlink(missing_ok=True)
    for tmp in Path(directory).glob("*.tmp"):
        # restes d'une écriture interrompue
        tmp.unlink(missing_ok=True)


def load_latest(directory: str | Path, fingerprint: str) -> dict | None:
    """Charge le checkpoint valide le plus récent du run, en sautant les fichiers abîmés."""
    for info in list_checkpoints(directory):
        if info.fingerprint not in (None, fingerprint):
            continue
        try:
            payload = torch.load(info.path, map_location="cpu", weights_only=True)
        except Exception:
            continue
        if payload.get("fingerprint") == fingerprint:
            return payload
    return None


def choose_source(local_epoch: int | None, swarm_epoch: int | None) -> str:
    """D'où repartir au démarrage.

    - "peers" : le réseau (entraîneurs ou gardien) a un état plus récent, on le télécharge ;
    - "local" : notre checkpoint est le plus récent, on repart de lui et on le partage ;
    - "fresh" : rien nulle part, on part des poids initiaux.
    """
    if swarm_epoch is not None and swarm_epoch > 0 and (local_epoch is None or swarm_epoch > local_epoch):
        return "peers"
    if local_epoch is not None:
        return "local"
    return "fresh"
