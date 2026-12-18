"""Scénario de la phase 0 : un pair meurt en plein entraînement, un autre arrive en retard.

    python scenario.py

Attendu :
- a, b et c (c en client_mode) avancent sur les mêmes époques ;
- après le kill -9 de b, a et c continuent et leur époque augmente encore ;
- d rejoint en cours de route et reprend l'époque du réseau au lieu de repartir de 0.
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
events = []
lock = threading.Lock()


def spawn(*args):
    proc = subprocess.Popen(
        [PY, os.path.join(HERE, "peer.py"), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        cwd=HERE,
    )

    def pump():
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev["t"] = round(time.time() - T0, 1)
            with lock:
                events.append(ev)
            print(ev, flush=True)

    threading.Thread(target=pump, daemon=True).start()
    return proc


def epochs(name, after=0.0):
    with lock:
        return [e["epoch"] for e in events if e.get("name") == name and e["event"] == "epoch" and e["t"] >= after]


T0 = time.time()
boot = spawn("bootstrap")
while not any(e["event"] == "ready" for e in events):
    time.sleep(0.2)
maddr = next(e for e in events if e["event"] == "ready")["maddrs"][0]

a = spawn("train", "--peers", maddr, "--name", "a", "--seconds", "100")
b = spawn("train", "--peers", maddr, "--name", "b", "--seconds", "100")
c = spawn("train", "--peers", maddr, "--name", "c", "--seconds", "100", "--client")

time.sleep(40)
kill_t = time.time() - T0
print(f"--- kill -9 de b à t={kill_t:.1f}s", flush=True)
b.send_signal(signal.SIGKILL)

time.sleep(15)
d = spawn("train", "--peers", maddr, "--name", "d", "--seconds", "40")

for p in (a, c, d):
    p.wait()
boot.send_signal(signal.SIGINT)
boot.wait(timeout=10)

joined_d = next((e for e in events if e.get("name") == "d" and e["event"] == "joined"), None)
a_after, c_after = epochs("a", kill_t), epochs("c", kill_t)
a_before = epochs("a")[: len(epochs("a")) - len(a_after)]

report = {
    "epoch_a_au_kill": a_before[-1] if a_before else None,
    "epochs_a_apres_kill": a_after,
    "epochs_c_apres_kill": c_after,
    "epoch_d_en_arrivant": joined_d and joined_d["epoch"],
    "derniere_loss_a": next((e["loss"] for e in reversed(events) if e.get("name") == "a" and "loss" in e), None),
}
print(json.dumps(report, indent=2))
ok = (
    bool(a_after)
    and bool(c_after)
    and a_before
    and max(a_after) > a_before[-1]
    and joined_d is not None
    and joined_d["epoch"] > 0
)
print("RÉUSSI" if ok else "ÉCHEC")
sys.exit(0 if ok else 1)
