"""Échanges avec l'app : une ligne JSON par message.

Le worker écrit ses événements sur stdout et lit ses commandes sur stdin. Tout le
reste (journaux de hivemind, avertissements, print égarés) part sur stderr, pour
que l'app ne reçoive sur stdout que du JSON valide.

Événements : status, metrics, peers, checkpoint, log, error.
Commandes : pause, resume, stop, set_vram_limit.
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
from typing import Any

STATES = ("starting", "connecting", "syncing", "training", "paused", "stopping", "error")
COMMANDS = ("pause", "resume", "stop", "set_vram_limit")

_out = None
_in = None
_out_lock = threading.Lock()


def take_stdio() -> None:
    """Réserve le vrai stdin et le vrai stdout au protocole.

    sys.stdout part vers stderr et sys.stdin devient /dev/null. hivemind lance ses
    processus avec fork, et chaque enfant ferme sys.stdin au démarrage : si notre
    thread de lecture tient alors le verrou de sys.stdin, l'enfant reste bloqué
    pour toujours. On lit donc les commandes sur une copie du descripteur 0.
    """
    global _out, _in
    if _out is not None:
        return
    _out = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1, encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr

    _in = os.fdopen(os.dup(sys.stdin.fileno()), "r", encoding="utf-8")
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, sys.stdin.fileno())
    os.close(devnull)
    sys.stdin = open(os.devnull, encoding="utf-8")


def emit(event: str, **fields: Any) -> None:
    message = {"event": event, "time": round(time.time(), 3), **fields}
    line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    with _out_lock:
        (_out or sys.stdout).write(line + "\n")
        (_out or sys.stdout).flush()


def status(state: str, **fields: Any) -> None:
    assert state in STATES, state
    emit("status", state=state, **fields)


def parse_command(line: str) -> dict | None:
    """Renvoie la commande décodée, ou None si la ligne est vide ou invalide."""
    line = line.strip()
    if not line:
        return None
    try:
        message = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(message, dict) or message.get("command") not in COMMANDS:
        return None
    return message


class CommandReader:
    """Lit stdin dans un thread et range les commandes dans une file."""

    def __init__(self, stream=None):
        self.stream = stream or _in or sys.stdin
        self.queue: queue.Queue[dict] = queue.Queue()
        self.closed = threading.Event()
        threading.Thread(target=self._run, name="commands", daemon=True).start()

    def _run(self) -> None:
        for line in self.stream:
            command = parse_command(line)
            if command is not None:
                self.queue.put(command)
            elif line.strip():
                emit("log", level="warning", message=f"commande ignorée : {line.strip()[:200]}")
        # stdin fermé : l'app est partie, on s'arrête proprement
        self.closed.set()
        self.queue.put({"command": "stop", "reason": "stdin fermé"})

    def poll(self) -> list[dict]:
        commands = []
        while True:
            try:
                commands.append(self.queue.get_nowait())
            except queue.Empty:
                return commands

    def wait(self, timeout: float) -> dict | None:
        try:
            return self.queue.get(timeout=timeout)
        except queue.Empty:
            return None
