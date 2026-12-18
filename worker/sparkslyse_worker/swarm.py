"""Connexion à l'essaim : DHT, métriques partagées, liste des pairs.

Clés publiées dans la DHT, toutes préfixées par run_id :
    <run_id>_metrics   une entrée par entraîneur (sous-clé = sa clé publique)
    <run_id>_gardien   l'époque que détient le gardien et l'heure de sa dernière sauvegarde
"""

from __future__ import annotations

import math
import statistics
import time
from dataclasses import asdict, dataclass

import hivemind
from hivemind.utils import get_dht_time

METRICS_TTL = 60.0          # une entrée disparaît si le pair ne la renouvelle pas
GARDIEN_TTL = 120.0

# N'importe quel pair peut écrire sous ces clés : tout ce qu'on y lit est borné.
MAX_PEERS = 500
MAX_EPOCH = 10_000_000
MAX_SAMPLES_PER_SECOND = 100_000.0
MAX_SAMPLES_TOTAL = 10**13
MAX_LOSS = 100.0
MAX_TEXT = {"name": 32, "device": 64}


@dataclass
class PeerMetrics:
    name: str               # pseudo choisi dans l'app, vide sinon
    epoch: int
    samples_per_second: float
    samples_total: int      # séquences traitées depuis le lancement
    loss: float | None
    client_mode: bool
    device: str


def make_dht(
    initial_peers: list[str],
    *,
    client_mode: bool,
    host_port: int = 0,
    identity_path: str | None = None,
    announce_maddrs: list[str] | None = None,
) -> hivemind.DHT:
    host_maddrs = [f"/ip4/0.0.0.0/tcp/{host_port}", f"/ip4/0.0.0.0/udp/{host_port}/quic"]
    return hivemind.DHT(
        initial_peers=initial_peers,
        start=True,
        client_mode=client_mode,
        host_maddrs=host_maddrs,
        announce_maddrs=announce_maddrs,
        identity_path=identity_path,
        # Les pairs derrière une box passent par un relais (le gardien en sert)
        use_relay=True,
        use_auto_relay=client_mode,
    )


def peer_id(dht: hivemind.DHT) -> str:
    return str(dht.peer_id)


def publish_metrics(dht: hivemind.DHT, run_id: str, metrics: PeerMetrics) -> None:
    dht.store(
        key=f"{run_id}_metrics",
        subkey=peer_id(dht),
        value=asdict(metrics),
        expiration_time=get_dht_time() + METRICS_TTL,
        return_future=True,
    )


def _number(value, low: float, high: float) -> float | None:
    """Le nombre s'il est fini et dans [low, high], sinon None (booléens refusés)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or not low <= value <= high:
        return None
    return value


def _text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(c for c in value if c.isprintable())[:limit].strip()


def clean_peer(subkey, value) -> dict | None:
    """Une entrée de métriques publiée par un pair, ramenée à des types et des bornes sûrs.

    Renvoie None si l'entrée est inutilisable (pas un dict, pas d'époque valide).
    Le peer_id vient toujours de la sous-clé DHT, jamais du contenu publié.
    """
    if not isinstance(value, dict):
        return None
    epoch = _number(value.get("epoch"), 0, MAX_EPOCH)
    if epoch is None:
        return None
    return {
        "peer_id": str(subkey)[:128],
        "name": _text(value.get("name"), MAX_TEXT["name"]),
        "epoch": int(epoch),
        "samples_per_second": float(_number(value.get("samples_per_second"), 0, MAX_SAMPLES_PER_SECOND) or 0.0),
        "samples_total": int(_number(value.get("samples_total"), 0, MAX_SAMPLES_TOTAL) or 0),
        "loss": _number(value.get("loss"), 0, MAX_LOSS),
        "client_mode": value.get("client_mode") is True,
        "device": _text(value.get("device"), MAX_TEXT["device"]),
    }


def fetch_peers(dht: hivemind.DHT, run_id: str) -> list[dict]:
    entry = dht.get(f"{run_id}_metrics", latest=True)
    if entry is None or not isinstance(entry.value, dict):
        return []
    peers = []
    for subkey, item in entry.value.items():
        peer = clean_peer(subkey, getattr(item, "value", None))
        if peer is not None:
            peers.append(peer)
    peers.sort(key=lambda p: p["samples_total"], reverse=True)
    return peers[:MAX_PEERS]


def consensus_epoch(peers: list[dict]) -> int | None:
    """Époque de l'essaim d'après les pairs : la médiane basse, pas le maximum.

    Un pair qui annonce une époque délirante ne déplace pas la médiane tant que
    les pairs honnêtes sont majoritaires.
    """
    epochs = [p["epoch"] for p in peers]
    return statistics.median_low(epochs) if epochs else None


def publish_gardien(dht: hivemind.DHT, run_id: str, epoch: int, last_save: float | None, last_push: float | None):
    dht.store(
        key=f"{run_id}_gardien",
        value={"epoch": epoch, "last_save": last_save, "last_push": last_push, "time": time.time()},
        expiration_time=get_dht_time() + GARDIEN_TTL,
        return_future=True,
    )


def clean_gardien(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    epoch = _number(value.get("epoch"), 0, MAX_EPOCH)
    if epoch is None:
        return None
    now = time.time()
    when = lambda key: _number(value.get(key), 0, now + 3600)  # noqa: E731
    return {"epoch": int(epoch), "last_save": when("last_save"), "last_push": when("last_push"), "time": when("time")}


def fetch_gardien(dht: hivemind.DHT, run_id: str) -> dict | None:
    entry = dht.get(f"{run_id}_gardien", latest=True)
    return clean_gardien(entry.value) if entry is not None else None
