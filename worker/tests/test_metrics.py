"""Métriques publiées par les autres pairs : n'importe qui peut écrire dans la DHT."""

import math

from sparkslyse_worker import swarm
from sparkslyse_worker.gardien import Gardien

HONEST = {
    "name": "Clémence",
    "epoch": 40,
    "samples_per_second": 20.5,
    "samples_total": 1200,
    "loss": 3.1,
    "client_mode": False,
    "device": "NVIDIA GeForce RTX 4070",
}


def test_honest_peer_kept_as_is():
    assert swarm.clean_peer("QmA", HONEST) == {"peer_id": "QmA", **HONEST}


def test_peer_id_comes_from_subkey():
    peer = swarm.clean_peer("QmA", {**HONEST, "peer_id": "QmVictime"})
    assert peer["peer_id"] == "QmA"


def test_unusable_entries_dropped():
    for value in (None, "texte", [1, 2], {}, {"epoch": "40"}, {"epoch": -1}, {"epoch": True},
                  {"epoch": math.nan}, {"epoch": 10**12}):
        assert swarm.clean_peer("QmA", value) is None, value


def test_bad_fields_neutralised():
    peer = swarm.clean_peer("QmA", {
        "epoch": 40.0,
        "loss": "x",
        "samples_per_second": math.inf,
        "samples_total": -5,
        "client_mode": "oui",
        "name": "<b>trop long</b>\x1b[31m" + "x" * 100,
        "device": 12,
    })
    assert peer["epoch"] == 40 and isinstance(peer["epoch"], int)
    assert peer["loss"] is None
    assert peer["samples_per_second"] == 0.0
    assert peer["samples_total"] == 0
    assert peer["client_mode"] is False
    assert len(peer["name"]) == 32 and "\x1b" not in peer["name"]
    assert peer["device"] == ""


def test_consensus_ignores_one_inflated_epoch():
    peers = [swarm.clean_peer(f"Qm{i}", {**HONEST, "epoch": e}) for i, e in enumerate([40, 41, 40, 9_000_000])]
    assert swarm.consensus_epoch(peers) == 40
    assert swarm.consensus_epoch([]) is None


def test_gardien_entry_validated():
    assert swarm.clean_gardien({"epoch": "12"}) is None
    entry = swarm.clean_gardien({"epoch": 12, "last_save": "hier", "last_push": 1.0e9, "time": 1.0e9})
    assert entry == {"epoch": 12, "last_save": None, "last_push": 1.0e9, "time": 1.0e9}


def test_gardien_math_survives_mixed_peers():
    good = swarm.clean_peer("QmA", HONEST)
    odd = swarm.clean_peer("QmB", {"epoch": 41, "loss": "x", "samples_per_second": "vite"})
    g = Gardien.__new__(Gardien)
    g.peers = [good, odd]
    assert g.swarm_loss() == 3.1
    assert swarm.consensus_epoch(g.peers) == 40
