"""Essaim complet sur une machine : gardien + workers en gabarit debug, sur CPU.

Lent (3 à 5 minutes), donc lancé seulement à la demande :
    pytest -m swarm -s
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.swarm

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "debug.toml"
BIN = Path(sys.executable).parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Proc:
    """Un processus lancé dans son propre groupe, pour tuer aussi son p2pd."""

    def __init__(self, name, argv, log_dir: Path):
        self.name = name
        self.events: list[dict] = []
        self.err = open(log_dir / f"{name}.err", "w")
        self.p = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.err,
            text=True,
            start_new_session=True,
        )
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.p.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            self.events.append(event)
            if event["event"] in ("synced", "checkpoint", "status", "epoch"):
                summary = {k: event.get(k) for k in ("state", "source", "epoch", "loss", "where") if k in event}
                print(f"[{self.name}] {event['event']} {summary}", flush=True)

    def epoch(self) -> int:
        epochs = [e["epoch"] for e in self.events if e["event"] in ("epoch", "synced") and "epoch" in e]
        return max(epochs, default=-1)

    def first(self, event: str) -> dict | None:
        return next((e for e in self.events if e["event"] == event), None)

    def wait_for(self, predicate, timeout: float, what: str):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            if self.p.poll() is not None:
                raise AssertionError(f"{self.name} s'est arrêté (code {self.p.returncode}) avant : {what}")
            time.sleep(0.5)
        raise AssertionError(f"{self.name} : délai dépassé pour « {what} »")

    def send(self, command: str):
        self.p.stdin.write(json.dumps({"command": command}) + "\n")
        self.p.stdin.flush()

    def stop(self, timeout=60):
        self.send("stop")
        self.p.wait(timeout=timeout)

    def kill(self):
        try:
            os.killpg(self.p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.p.wait(timeout=10)


def gardien_status(port: int) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/status.json", timeout=5) as r:
        return json.loads(r.read())


def start_gardien(tmp: Path, port: int, status_port: int) -> Proc:
    return Proc(
        "gardien",
        [str(BIN / "sparkslyse-gardien"), "--config", str(CONFIG), "--data-dir", str(tmp / "gardien"),
         "--port", str(port), "--status-port", str(status_port), "--no-hub"],
        tmp,
    )


def wait_status(status_port: int, timeout=60) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            return gardien_status(status_port)
        except OSError:
            time.sleep(0.5)
    raise AssertionError("le gardien ne répond pas")


def start_worker(tmp: Path, name: str, peers: list[str], *extra) -> Proc:
    return Proc(
        name,
        [str(BIN / "sparkslyse-worker"), "--config", str(CONFIG), "--data-dir", str(tmp / name),
         "--name", name, "--initial-peers", *peers, *extra],
        tmp,
    )


def test_swarm_survives_disconnections(tmp_path):
    procs: list[Proc] = []
    try:
        port, status_port = free_port(), free_port()
        gardien = start_gardien(tmp_path, port, status_port)
        procs.append(gardien)
        status = wait_status(status_port)
        peers = [m for m in status["gardien"]["initial_peers"] if "/127.0.0.1/tcp/" in m]
        assert peers, status["gardien"]["initial_peers"]

        # 1. trois entraîneurs, dont un en client_mode (derrière une box)
        a = start_worker(tmp_path, "a", peers)
        b = start_worker(tmp_path, "b", peers)
        c = start_worker(tmp_path, "c", peers, "--client", "on")
        procs += [a, b, c]
        a.wait_for(lambda: a.epoch() >= 6, 240, "époque 6")

        # 2. b disparaît sans prévenir, les autres continuent
        b.kill()
        at_kill = a.epoch()
        a.wait_for(lambda: a.epoch() >= at_kill + 3, 120, "3 époques après la perte de b")
        c.wait_for(lambda: c.epoch() >= at_kill + 2, 60, "c continue aussi")

        # 3. le gardien sauvegarde l'état du réseau
        gardien.wait_for(
            lambda: gardien_status(status_port)["gardien"]["epoch"] >= 2 and gardien_status(status_port)["checkpoints"],
            120,
            "premier checkpoint du gardien",
        )

        # 4. tout le monde part : sauvegarde locale à l'arrêt
        a.stop()
        c.stop()
        saved_a = max(e["epoch"] for e in a.events if e["event"] == "checkpoint")
        gardien_epoch = gardien_status(status_port)["gardien"]["epoch"]
        print(f"essaim vide : a a sauvegardé l'époque {saved_a}, le gardien détient {gardien_epoch}")

        # 5. un nouveau venu repart de l'état du gardien, pas de zéro
        d = start_worker(tmp_path, "d", peers)
        procs.append(d)
        d.wait_for(lambda: d.first("synced") is not None, 120, "synchronisation de d")
        synced_d = d.first("synced")
        assert synced_d["source"] == "peers" and synced_d["epoch"] >= gardien_epoch > 0, synced_d

        # 6. a revient avec son checkpoint local, plus récent que le gardien
        a2 = start_worker(tmp_path, "a", peers)
        procs.append(a2)
        a2.wait_for(lambda: a2.first("synced") is not None, 120, "synchronisation de a")
        assert a2.first("synced")["epoch"] >= saved_a, a2.first("synced")
        d.wait_for(lambda: d.epoch() >= saved_a, 120, "d rattrape l'époque de a")

        # 7. le gardien redémarre et relit son disque
        gardien.p.send_signal(signal.SIGINT)
        gardien.p.wait(timeout=60)
        before = max(c["epoch"] for c in gardien_status_from_disk(tmp_path))
        gardien2 = start_gardien(tmp_path, port, status_port)
        procs.append(gardien2)
        status = wait_status(status_port)
        assert status["gardien"]["epoch"] >= before, (status["gardien"], before)
    finally:
        for p in procs:
            if p.p.poll() is None:
                p.kill()


def gardien_status_from_disk(tmp: Path) -> list[dict]:
    from sparkslyse_worker import checkpoint

    directory = tmp / "gardien" / "checkpoints" / "sparkslyse-test"
    return [c.as_dict() for c in checkpoint.list_checkpoints(directory)]
