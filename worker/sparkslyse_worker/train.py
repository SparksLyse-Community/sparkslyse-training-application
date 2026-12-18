"""Le worker : rejoint l'essaim, entraîne, sauvegarde, rend compte à l'app.

    sparkslyse-worker --config run.toml
    sparkslyse-worker --config run.toml --preset debug --initial-peers <maddr>

stdout ne porte que le protocole JSON (voir protocol.py). Le reste va sur stderr.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import signal
import time
from functools import partial
from pathlib import Path

import torch

from . import checkpoint, data, hardware, protocol, swarm
from .config import RunConfig, load
from .model import build_model, count_parameters

DEFAULT_DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "SparksLyse"

METRICS_EVERY = 5.0         # secondes entre deux événements metrics vers l'app
PUBLISH_EVERY = 20.0        # secondes entre deux publications dans la DHT
PEERS_EVERY = 15.0          # secondes entre deux relevés de la liste des pairs
SYNC_WAIT = 30.0            # attente maximale de l'état du réseau au démarrage
MAX_BAD_LOSSES = 10         # pertes non finies d'affilée avant de recharger l'état


class ClippedAdamW(torch.optim.AdamW):
    """AdamW qui écrête la norme des gradients moyennés juste avant de les appliquer."""

    def __init__(self, params, max_grad_norm: float = 1.0, **kwargs):
        super().__init__(params, **kwargs)
        self.max_grad_norm = max_grad_norm

    @torch.no_grad()
    def step(self, closure=None):
        if self.max_grad_norm:
            params = [p for group in self.param_groups for p in group["params"] if p.grad is not None]
            torch.nn.utils.clip_grad_norm_(params, self.max_grad_norm)
        return super().step(closure)


def cosine_with_warmup(optimizer, warmup: int, total: int, min_ratio: float):
    def factor(epoch: int) -> float:
        if epoch < warmup:
            return (epoch + 1) / max(1, warmup)
        progress = min(1.0, (epoch - warmup) / max(1, total - warmup))
        return min_ratio + (1 - min_ratio) * 0.5 * (1 + math.cos(math.pi * progress))

    return torch.optim.lr_scheduler.LambdaLR(optimizer, factor)


def make_optimizer(cfg: RunConfig, dht, model, plan: hardware.BatchPlan, client_mode: bool):
    import hivemind
    from hivemind.compression import Float16Compression

    o = cfg.optim
    decay, no_decay = [], []
    for name, p in model.named_parameters():
        (no_decay if p.ndim < 2 or "norm" in name else decay).append(p)
    groups = [{"params": decay, "weight_decay": o.weight_decay}, {"params": no_decay, "weight_decay": 0.0}]

    return hivemind.Optimizer(
        dht=dht,
        run_id=cfg.run.id,
        params=groups,
        optimizer=partial(ClippedAdamW, lr=o.lr, betas=tuple(o.adam_betas), max_grad_norm=o.max_grad_norm),
        scheduler=partial(cosine_with_warmup, warmup=o.warmup_epochs, total=o.total_epochs, min_ratio=o.min_lr_ratio),
        target_batch_size=o.target_batch_size,
        batch_size_per_step=plan.batch_size_per_step,
        matchmaking_time=o.matchmaking_time,
        averaging_timeout=o.averaging_timeout,
        offload_optimizer=True,
        delay_optimizer_step=True,
        delay_grad_averaging=True,
        grad_compression=Float16Compression(),
        state_averaging_compression=Float16Compression(),
        client_mode=client_mode,
        verbose=False,
    )


def catch_up_scheduler(averager) -> None:
    """Avance le scheduler jusqu'à l'époque de l'averager (après un chargement local)."""
    scheduler = averager.scheduler
    if scheduler is not None:
        while scheduler._step_count <= averager.local_epoch:
            scheduler.step()


class Worker:
    def __init__(self, args):
        self.args = args
        self.cfg = load(args.config)
        if args.preset and args.preset != self.cfg.model.preset:
            # Un autre gabarit ne doit jamais rejoindre le vrai run
            self.cfg.run.id = f"{self.cfg.run.id}-{args.preset}"
            self.cfg.model.preset = args.preset
        if args.initial_peers:
            self.cfg.run.initial_peers = args.initial_peers
        self.fingerprint = self.cfg.fingerprint()
        self.data_dir = Path(args.data_dir)
        self.ckpt_dir = self.data_dir / "checkpoints" / self.cfg.run.id
        self.stop_requested = False
        self.paused = False
        self.vram_limit = args.vram_limit
        self.samples_total = 0
        self.loss_ema: float | None = None
        self.last_saved_epoch = -1

    # ------------------------------------------------------------------ démarrage

    def start(self):
        protocol.status("starting")
        self.hw = hardware.detect(str(self.data_dir))
        self.plan = hardware.plan_batch(self.hw, self.cfg.model.preset, self.vram_limit)
        self.device = torch.device(self.hw.device)
        self.apply_vram_limit()
        protocol.emit("hardware", **self.hw.as_dict(), plan={**vars(self.plan), "batch_size_per_step": self.plan.batch_size_per_step})

        self.model = build_model(self.cfg.model.preset)
        local = checkpoint.load_latest(self.ckpt_dir, self.fingerprint)
        if local is not None:
            self.model.load_state_dict(local["model"])
            protocol.emit("log", level="info", message=f"checkpoint local trouvé, époque {local['epoch']}")
        self.model.to(self.device)
        if self.plan.gradient_checkpointing:
            self.model.gradient_checkpointing_enable()
        self.model.train()
        protocol.emit("model", preset=self.cfg.model.preset, parameters=count_parameters(self.model), run_id=self.cfg.run.id)

        protocol.status("connecting", initial_peers=self.cfg.run.initial_peers)
        self.client_mode = {"on": True, "off": False}.get(self.args.client, self.hw.wsl)
        identity = self.data_dir / "identity.key"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.dht = swarm.make_dht(
            self.cfg.run.initial_peers,
            client_mode=self.client_mode,
            host_port=self.args.port,
            identity_path=str(identity),
        )
        self.opt = make_optimizer(self.cfg, self.dht, self.model, self.plan, self.client_mode)
        # hivemind ignore SIGINT dans ce processus en lançant ses averagers : on le
        # rétablit pour que Ctrl+C sauvegarde et quitte proprement.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        if local is not None and local.get("optimizer"):
            self.opt.load_state_dict(local["optimizer"])
            catch_up_scheduler(self.opt.state_averager)
        self.sync_at_start(local_epoch=local["epoch"] if local else None)
        self.last_saved_epoch = self.opt.local_epoch

    def swarm_epoch(self) -> int | None:
        epochs = []
        if self.opt.tracker.fetched_global_progress_this_epoch.is_set():
            epochs.append(self.opt.tracker.global_epoch)
        gardien = swarm.fetch_gardien(self.dht, self.cfg.run.id)
        if gardien and isinstance(gardien.get("epoch"), int):
            epochs.append(gardien["epoch"])
        return max(epochs) if epochs else None

    def sync_at_start(self, local_epoch: int | None):
        protocol.status("syncing")
        self.opt.tracker.fetched_global_progress_this_epoch.wait(timeout=SYNC_WAIT)
        remote = self.swarm_epoch()
        source = checkpoint.choose_source(local_epoch, remote)
        protocol.emit("log", level="info", message=f"démarrage : local={local_epoch} réseau={remote} → {source}")
        if source in ("peers", "fresh"):
            # "fresh" tente quand même : un pair peut avoir un état sans encore l'avoir annoncé
            self.opt.load_state_from_peers()
        if not self.client_mode:
            # Les autres viendront chercher notre état si c'est le plus récent
            self.opt.state_averager.state_sharing_priority = self.opt.local_epoch
        protocol.emit("synced", source=source, epoch=self.opt.local_epoch)

    # ------------------------------------------------------------------ boucle

    def handle(self, command: dict):
        name = command["command"]
        if name == "pause" and not self.paused:
            self.paused = True
            protocol.status("paused", epoch=self.opt.local_epoch)
        elif name == "resume" and self.paused:
            self.paused = False
            protocol.status("training", epoch=self.opt.local_epoch)
        elif name == "stop":
            self.stop_requested = True
        elif name == "set_vram_limit":
            gib = command.get("gib")
            valid = isinstance(gib, (int, float)) and not isinstance(gib, bool) and 0 < gib < 1024
            self.vram_limit = float(gib) if valid else None
            self.apply_vram_limit()
            self.plan = hardware.plan_batch(self.hw, self.cfg.model.preset, self.vram_limit)
            if self.plan.gradient_checkpointing:
                self.model.gradient_checkpointing_enable()
            else:
                self.model.gradient_checkpointing_disable()
            # batch_size_per_step ne bouge pas (TARGET_STEP) : hivemind.Optimizer reste valable
            protocol.emit("log", level="info", message=f"lot ajusté : {self.plan.micro_batch} × {self.plan.accumulation}")

    def apply_vram_limit(self):
        """Plafonne vraiment la mémoire que PyTorch peut prendre sur la carte."""
        if self.device.type != "cuda" or self.hw.vram_gib <= 0:
            return
        fraction = 1.0 if not self.vram_limit else min(1.0, self.vram_limit / self.hw.vram_gib)
        torch.cuda.set_per_process_memory_fraction(fraction, 0)
        torch.cuda.empty_cache()

    def next_batch(self) -> torch.Tensor:
        rows = [next(self.rows) for _ in range(self.plan.micro_batch)]
        return torch.stack(rows).to(self.device, non_blocking=True)

    def run(self, commands: protocol.CommandReader):
        self.seed = random.SystemRandom().randrange(2**31)
        self.rows = data.rows(self.cfg, self.seed)
        amp = getattr(torch, self.plan.amp_dtype) if self.plan.amp_dtype else None
        scaler = None
        if amp is torch.float16:
            import hivemind

            scaler = hivemind.GradScaler()

        deadline = time.time() + self.args.seconds if self.args.seconds else None
        last_metrics = last_publish = last_peers = 0.0
        last_epoch = self.opt.local_epoch
        window_start, window_samples = time.time(), 0
        bad_losses = 0
        protocol.status("training", epoch=last_epoch)

        while not self.stop_requested:
            for command in commands.poll():
                self.handle(command)
            if deadline and time.time() > deadline:
                break
            if self.paused:
                command = commands.wait(timeout=1.0)
                if command:
                    self.handle(command)
                continue

            # --- une étape : `accumulation` passes, puis opt.step()
            step_loss = 0.0
            for _ in range(self.plan.accumulation):
                batch = self.next_batch()
                with torch.autocast(self.device.type, dtype=amp, enabled=amp is not None):
                    loss = self.model(input_ids=batch, labels=batch).loss / self.plan.accumulation
                (scaler.scale(loss) if scaler else loss).backward()
                step_loss += loss.item()

            if not math.isfinite(step_loss):
                bad_losses += 1
                self.opt.zero_grad()
                if bad_losses >= MAX_BAD_LOSSES:
                    protocol.emit("log", level="warning", message="loss non finie, on recharge l'état du réseau")
                    protocol.status("syncing")
                    self.opt.load_state_from_peers()
                    bad_losses = 0
                    protocol.status("training", epoch=self.opt.local_epoch)
                continue
            bad_losses = 0

            self.opt.step(batch_size=self.plan.batch_size_per_step, grad_scaler=scaler)
            self.opt.zero_grad()
            self.samples_total += self.plan.batch_size_per_step
            window_samples += self.plan.batch_size_per_step
            self.loss_ema = step_loss if self.loss_ema is None else 0.95 * self.loss_ema + 0.05 * step_loss

            now = time.time()
            epoch = self.opt.local_epoch
            if epoch != last_epoch:
                last_epoch = epoch
                protocol.emit("epoch", epoch=epoch, loss=round(self.loss_ema, 4), lr=self.current_lr())
                if epoch - self.last_saved_epoch >= self.cfg.checkpoint.local_every:
                    self.save()
            if now - last_metrics >= METRICS_EVERY:
                sps = window_samples / max(1e-6, now - window_start)
                window_start, window_samples = now, 0
                self.emit_metrics(sps)
                last_metrics = now
                if now - last_publish >= PUBLISH_EVERY and self.opt.is_synchronized_with_peers():
                    self.publish(sps)
                    last_publish = now
            if now - last_peers >= PEERS_EVERY:
                self.emit_peers()
                last_peers = now

        self.shutdown()

    # ------------------------------------------------------------------ rendus

    def current_lr(self) -> float:
        return float(self.opt.opt.param_groups[0]["lr"])

    def emit_metrics(self, samples_per_second: float):
        progress = self.opt.tracker.global_progress
        protocol.emit(
            "metrics",
            epoch=self.opt.local_epoch,
            loss=round(self.loss_ema, 4) if self.loss_ema is not None else None,
            lr=self.current_lr(),
            samples_per_second=round(samples_per_second, 2),
            samples_total=self.samples_total,
            synchronized=self.opt.is_synchronized_with_peers(),
            global_epoch=progress.epoch,
            global_samples=progress.samples_accumulated,
            target_batch_size=progress.target_batch_size,
            peers_training=progress.num_peers,
        )

    def publish(self, samples_per_second: float):
        swarm.publish_metrics(
            self.dht,
            self.cfg.run.id,
            swarm.PeerMetrics(
                name=self.args.name,
                epoch=self.opt.local_epoch,
                samples_per_second=round(samples_per_second, 2),
                samples_total=self.samples_total,
                loss=round(self.loss_ema, 4) if self.loss_ema is not None else None,
                client_mode=self.client_mode,
                device=self.hw.name,
            ),
        )

    def emit_peers(self):
        try:
            peers = swarm.fetch_peers(self.dht, self.cfg.run.id)
            gardien = swarm.fetch_gardien(self.dht, self.cfg.run.id)
        except Exception as e:  # la DHT peut être momentanément injoignable
            protocol.emit("log", level="warning", message=f"liste des pairs indisponible : {e}")
            return
        protocol.emit("peers", me=swarm.peer_id(self.dht), peers=peers, gardien=gardien)

    def save(self):
        epoch = self.opt.local_epoch
        info = checkpoint.save(
            self.ckpt_dir,
            epoch=epoch,
            model_state={k: v.detach().cpu() for k, v in self.model.state_dict().items()},
            optimizer_state=self.opt.state_dict(),
            fingerprint=self.fingerprint,
            loss=round(self.loss_ema, 4) if self.loss_ema is not None else None,
            keep=self.cfg.checkpoint.keep_local,
        )
        self.last_saved_epoch = epoch
        protocol.emit("checkpoint", where="local", **info.as_dict())

    def shutdown(self):
        protocol.status("stopping", epoch=self.opt.local_epoch)
        if self.opt.local_epoch > 0 and self.opt.local_epoch != self.last_saved_epoch:
            self.save()
        self.opt.shutdown()
        self.dht.shutdown()


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="sparkslyse-worker", description=__doc__.splitlines()[0])
    p.add_argument("--config", default="run.toml")
    p.add_argument("--preset", choices=["336m", "debug"], help="remplace [model].preset")
    p.add_argument("--initial-peers", nargs="*", help="remplace [run].initial_peers")
    p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    p.add_argument("--name", default="", help="pseudo affiché aux autres contributeurs")
    p.add_argument("--client", choices=["auto", "on", "off"], default="auto",
                   help="client_mode : auto l'active sous WSL2")
    p.add_argument("--port", type=int, default=0, help="port d'écoute, 0 = au hasard")
    p.add_argument("--vram-limit", type=float, help="plafond de VRAM en Gio")
    p.add_argument("--seconds", type=float, help="s'arrêter après cette durée (tests)")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    protocol.take_stdio()
    worker = Worker(args)
    commands = protocol.CommandReader()
    signal.signal(signal.SIGTERM, lambda *_: setattr(worker, "stop_requested", True))
    code = 0
    try:
        worker.start()
        worker.run(commands)
    except KeyboardInterrupt:
        worker.stop_requested = True
        try:
            worker.shutdown()
        except Exception:
            pass
    except Exception as e:
        import traceback

        traceback.print_exc()
        protocol.status("error", message=f"{type(e).__name__}: {e}")
        code = 1
    # Les threads de datasets et de hivemind font parfois planter la sortie normale
    # de Python ; tout est déjà sauvegardé, on sort directement.
    os._exit(code)


if __name__ == "__main__":
    main()
