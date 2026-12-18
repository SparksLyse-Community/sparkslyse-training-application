"""Le gardien : pair fixe sur un serveur, qui garde l'état du run.

    sparkslyse-gardien --config run.toml --data-dir /data --port 31337 --announce /dns4/marvideo.fr/tcp/31337

Il n'entraîne pas. Il :
- sert de pair d'entrée et de relais aux contributeurs derrière une box ;
- récupère l'état de l'essaim toutes les `save_every` époques et l'écrit sur disque ;
- pousse le modèle sur le Hub Hugging Face toutes les `push_every_minutes` (si HF_TOKEN est défini) ;
- partage son état, pour qu'un contributeur qui arrive dans un essaim vide reparte du dernier point ;
- sert /status.json pour l'app et le site.

Au démarrage il repart de son dernier checkpoint disque, sinon de celui du Hub.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import signal
import threading
import time
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import torch

from . import checkpoint, swarm
from .config import RunConfig, load
from .model import build_model
from .train import ClippedAdamW, catch_up_scheduler, cosine_with_warmup

log = logging.getLogger("gardien")

LOOP_EVERY = 10.0
HISTORY_MAX = 5000
HUB_RESUME_FILE = "resume/ckpt.pt"
LOAD_RETRY_FIRST = 30.0     # après un chargement d'état sans progrès, on attend avant de réessayer
LOAD_RETRY_MAX = 600.0


class Gardien:
    def __init__(self, args):
        self.args = args
        self.cfg: RunConfig = load(args.config)
        if args.preset and args.preset != self.cfg.model.preset:
            self.cfg.run.id = f"{self.cfg.run.id}-{args.preset}"
            self.cfg.model.preset = args.preset
        self.fingerprint = self.cfg.fingerprint()
        self.data_dir = Path(args.data_dir)
        self.ckpt_dir = self.data_dir / "checkpoints" / self.cfg.run.id
        self.history_path = self.data_dir / f"{self.cfg.run.id}-history.jsonl"
        self.hub_token = os.environ.get("HF_TOKEN") if args.hub else None
        self.last_save: float | None = None
        self.last_push: float | None = None
        self.pushed_epoch = -1
        self.push_thread: threading.Thread | None = None
        self.load_failures = 0
        self.next_load_at = 0.0
        self.status_body = b"{}"
        self.peers: list[dict] = []
        self.history: list[dict] = self._read_history()
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ état

    def _restore(self) -> dict | None:
        local = checkpoint.load_latest(self.ckpt_dir, self.fingerprint)
        if local is not None:
            log.info("repris du disque, époque %s", local["epoch"])
            return local
        if self.hub_token is not None or self.args.hub:
            try:
                from huggingface_hub import hf_hub_download

                path = hf_hub_download(self.cfg.gardien.hub_repo, HUB_RESUME_FILE, token=self.hub_token)
                # weights_only : un fichier du Hub ne doit pas pouvoir exécuter de code ici
                payload = torch.load(path, map_location="cpu", weights_only=True)
                if payload.get("fingerprint") == self.fingerprint:
                    log.info("repris du Hub, époque %s", payload["epoch"])
                    return payload
            except Exception as e:
                log.info("pas de checkpoint sur le Hub (%s)", type(e).__name__)
        return None

    def start(self):
        from hivemind.compression import Float16Compression
        from hivemind.optim.state_averager import TrainingStateAverager

        self.model = build_model(self.cfg.model.preset)
        restored = self._restore()
        if restored is not None:
            self.model.load_state_dict(restored["model"])

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.dht = swarm.make_dht(
            self.cfg.run.initial_peers,
            client_mode=False,
            host_port=self.args.port,
            identity_path=str(self.data_dir / "gardien.key"),
            announce_maddrs=self.args.announce or None,
        )
        log.info("adresses du gardien, à mettre dans run.toml [run].initial_peers :")
        for maddr in self.dht.get_visible_maddrs():
            log.info("  %s", maddr)
        # /status.json ne montre que les adresses annoncées : get_visible_maddrs
        # contient aussi les IP internes du serveur. Sans --announce (tests), on les garde.
        if self.args.announce:
            self.public_maddrs = [f"{m}/p2p/{self.dht.peer_id}" for m in self.args.announce]
        else:
            self.public_maddrs = [str(m) for m in self.dht.get_visible_maddrs()]

        o = self.cfg.optim
        decay, no_decay = [], []
        for name, p in self.model.named_parameters():
            (no_decay if p.ndim < 2 or "norm" in name else decay).append(p)
        # Mêmes réglages que hivemind.Optimizer chez les entraîneurs : sinon l'état
        # téléchargé n'aurait pas la même forme.
        self.averager = TrainingStateAverager(
            dht=self.dht,
            prefix=f"{self.cfg.run.id}_state_averager",
            optimizer=partial(ClippedAdamW, lr=o.lr, betas=tuple(o.adam_betas), max_grad_norm=o.max_grad_norm),
            params=[{"params": decay, "weight_decay": o.weight_decay}, {"params": no_decay, "weight_decay": 0.0}],
            scheduler=partial(cosine_with_warmup, warmup=o.warmup_epochs, total=o.total_epochs, min_ratio=o.min_lr_ratio),
            offload_optimizer=True,
            custom_gradients=True,
            state_compression=Float16Compression(),
            client_mode=False,
            start=True,
        )
        if restored is not None and restored.get("optimizer"):
            state = restored["optimizer"]
            self.averager.local_epoch = state["state"].pop("local_epoch", restored["epoch"])
            self.averager.optimizer.load_state_dict(state)
            catch_up_scheduler(self.averager)
        self.averager.state_sharing_priority = self.epoch
        self.saved_epoch = self.epoch if restored is not None else -1
        # hivemind ignore SIGINT dans ce processus en lançant l'averager : on le
        # rétablit, et SIGTERM (docker stop, systemd) suit le même chemin.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.default_int_handler)

    @property
    def epoch(self) -> int:
        return self.averager.local_epoch

    def optimizer_state(self) -> dict:
        state = self.averager.optimizer.state_dict()
        state["state"]["local_epoch"] = self.epoch
        return state

    # ------------------------------------------------------------------ boucle

    def swarm_epoch(self) -> int:
        consensus = swarm.consensus_epoch(self.peers)
        return self.epoch if consensus is None else consensus

    def tick(self):
        self.peers = swarm.fetch_peers(self.dht, self.cfg.run.id)
        swarm_epoch = swarm.consensus_epoch(self.peers)

        if (
            swarm_epoch is not None
            and swarm_epoch >= self.epoch + self.cfg.gardien.save_every
            and time.time() >= self.next_load_at
        ):
            before = self.epoch
            # Délai court : si le pair choisi vient de partir, on réessaiera plus tard
            self.averager.load_state_from_peers(timeout=self.cfg.optim.averaging_timeout)
            if self.epoch > before:
                log.info("état récupéré : époque %s → %s", before, self.epoch)
                # load_state_from_peers a déjà recopié les poids dans self.model
                self.averager.state_sharing_priority = self.epoch
                self.load_failures = 0
                self.save()
            else:
                self.load_failures += 1
                delay = min(LOAD_RETRY_MAX, LOAD_RETRY_FIRST * 2 ** min(self.load_failures - 1, 5))
                self.next_load_at = time.time() + delay
                log.info("pas d'état plus récent obtenu, nouvel essai dans %.0f s", delay)

        self.record()
        swarm.publish_gardien(self.dht, self.cfg.run.id, self.epoch, self.last_save, self.last_push)

        minutes = (time.time() - (self.last_push or 0)) / 60
        pushing = self.push_thread is not None and self.push_thread.is_alive()
        if self.hub_token and not pushing and self.epoch > self.pushed_epoch and minutes >= self.cfg.gardien.push_every_minutes:
            self.start_push()
        self.refresh_status()

    def save(self):
        info = checkpoint.save(
            self.ckpt_dir,
            epoch=self.epoch,
            model_state={k: v.detach().cpu() for k, v in self.model.state_dict().items()},
            optimizer_state=self.optimizer_state(),
            fingerprint=self.fingerprint,
            loss=self.swarm_loss(),
            keep=self.cfg.gardien.keep,
        )
        self.saved_epoch = self.epoch
        self.last_save = info.saved_at
        log.info("checkpoint écrit : %s (%.1f Mo)", info.path, info.size_bytes / 1e6)

    def start_push(self):
        """Prépare l'envoi sur le Hub ici, puis l'envoie dans un fil à part.

        L'envoi pèse environ 5,5 Go et dure plusieurs minutes : pendant ce temps le
        gardien continue de suivre l'essaim et de s'annoncer dans la DHT.
        """
        latest = checkpoint.list_checkpoints(self.ckpt_dir)
        if not latest:
            return
        staging = self.data_dir / "hub-staging"
        shutil.rmtree(staging, ignore_errors=True)
        # Écrit maintenant, dans ce fil : load_state_from_peers réécrit les poids du modèle
        self.model.save_pretrained(staging, safe_serialization=True)
        resume = staging / HUB_RESUME_FILE
        resume.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(latest[0].path, resume)  # lien dur : la rotation peut effacer l'original
        except OSError:
            shutil.copy2(latest[0].path, resume)
        loss = self.swarm_loss()
        message = f"étape {latest[0].epoch}" + (f", loss {loss:.2f}" if loss is not None else "")
        self.push_thread = threading.Thread(
            target=self._push, args=(staging, latest[0].epoch, message), name="hub", daemon=True
        )
        self.push_thread.start()

    def _push(self, staging: Path, epoch: int, message: str):
        from huggingface_hub import HfApi

        repo = self.cfg.gardien.hub_repo
        api = HfApi(token=self.hub_token)
        try:
            api.create_repo(repo, exist_ok=True, private=self.args.hub_private)
            # Un seul commit pour les poids et l'état de reprise
            api.upload_folder(repo_id=repo, folder_path=str(staging), commit_message=message)
            if self.cfg.gardien.hub_squash:
                # Sans ça, chaque envoi ajoute une révision de 5,5 Go que le Hub garde pour toujours
                api.super_squash_history(repo_id=repo, commit_message=message)
        except Exception as e:
            log.warning("envoi sur le Hub impossible : %s", e)
            return
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self.pushed_epoch = epoch
        self.last_push = time.time()
        log.info("poussé sur %s : %s", repo, message)

    # ------------------------------------------------------------------ état public

    def swarm_loss(self) -> float | None:
        """Loss moyenne de l'essaim, pondérée par le débit de chaque pair."""
        rated = [(p["loss"], p["samples_per_second"]) for p in self.peers if p["loss"] is not None]
        total = sum(w for _, w in rated)
        if not rated:
            return None
        if total <= 0:
            return round(sum(l for l, _ in rated) / len(rated), 4)
        return round(sum(l * w for l, w in rated) / total, 4)

    def _read_history(self) -> list[dict]:
        try:
            lines = self.history_path.read_text(encoding="utf-8").splitlines()[-HISTORY_MAX:]
            return [json.loads(line) for line in lines if line.strip()]
        except (OSError, json.JSONDecodeError):
            return []

    def record(self):
        point = {
            "time": round(time.time()),
            "epoch": self.swarm_epoch(),
            "loss": self.swarm_loss(),
            "peers": len(self.peers),
            "samples_per_second": round(sum(p["samples_per_second"] for p in self.peers), 1),
        }
        with self.lock:
            last = self.history[-1] if self.history else None
            # Un point par époque suffit pour la courbe
            if last is None or last["epoch"] != point["epoch"]:
                self.history.append(point)
                self.history = self.history[-HISTORY_MAX:]
                with open(self.history_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(point) + "\n")

    def status(self) -> dict:
        with self.lock:
            history = list(self.history)
        o = self.cfg.optim
        swarm_epoch = self.swarm_epoch()
        # Le GPU de chaque contributeur ne regarde pas le public
        peers = [{k: v for k, v in p.items() if k != "device"} for p in self.peers]
        return {
            "run_id": self.cfg.run.id,
            "epoch": swarm_epoch,
            "total_epochs": o.total_epochs,
            "tokens": swarm_epoch * o.target_batch_size * self.cfg.data.seq_len,
            "loss": self.swarm_loss(),
            "peers": peers,
            "samples_per_second": round(sum(p["samples_per_second"] for p in self.peers), 1),
            "gardien": {
                "epoch": self.epoch,
                "last_save": self.last_save,
                "last_push": self.last_push,
                "hub_repo": self.cfg.gardien.hub_repo if self.hub_token else None,
                "initial_peers": self.public_maddrs,
            },
            "checkpoints": [c.as_dict() | {"path": Path(c.path).name} for c in checkpoint.list_checkpoints(self.ckpt_dir)],
            "history": history,
            "time": time.time(),
        }

    def refresh_status(self):
        """Calculé une fois par tour : une requête HTTP ne touche ni la DHT ni le disque."""
        self.status_body = json.dumps(self.status(), ensure_ascii=False).encode()

    def serve_status(self, port: int):
        gardien = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?")[0] not in ("/", "/status.json"):
                    self.send_error(404)
                    return
                body = gardien.status_body
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        threading.Thread(target=server.serve_forever, name="status", daemon=True).start()
        log.info("état servi sur http://0.0.0.0:%s/status.json", port)

    def run(self):
        self.refresh_status()
        self.serve_status(self.args.status_port or self.cfg.gardien.status_port)
        while True:
            started = time.time()
            try:
                self.tick()
            except Exception:
                log.exception("tour du gardien en échec, on réessaie")
            time.sleep(max(0.0, LOOP_EVERY - (time.time() - started)))


def main(argv=None):
    p = argparse.ArgumentParser(prog="sparkslyse-gardien", description=__doc__.splitlines()[0])
    p.add_argument("--config", default="run.toml")
    p.add_argument("--preset", choices=["336m", "debug"])
    p.add_argument("--data-dir", default="/data")
    p.add_argument("--port", type=int, default=31337)
    p.add_argument("--announce", nargs="*", help="multiaddrs publics, ex. /dns4/marvideo.fr/tcp/31337")
    p.add_argument("--status-port", type=int)
    p.add_argument("--hub", action=argparse.BooleanOptionalAction, default=True,
                   help="pousser sur le Hub et y chercher l'état au démarrage (HF_TOKEN requis pour pousser)")
    p.add_argument("--hub-private", action="store_true", help="créer le dépôt Hub en privé")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    gardien = Gardien(args)
    gardien.start()
    try:
        gardien.run()
    except KeyboardInterrupt:
        log.info("arrêt demandé, dernière sauvegarde")
        if gardien.epoch > gardien.saved_epoch:
            gardien.save()
        gardien.averager.shutdown()
        gardien.dht.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
