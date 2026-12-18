"""Un pair de l'essai de la phase 0.

    python peer.py bootstrap                      # pair d'amorçage, n'entraîne pas
    python peer.py train --peers <maddr> --name a # entraîneur

Chaque entraîneur apprend la même régression linéaire bruitée. Si les pairs
moyennent bien leurs gradients, ils avancent ensemble sur la même époque et la
loss baisse chez tous. Le script écrit une ligne JSON par événement sur stdout.
"""

import argparse
import json
import sys
import time

import torch

import hivemind

RUN_ID = "sparkslyse-spike"


def emit(**event):
    print(json.dumps(event), flush=True)


def bootstrap(args):
    dht = hivemind.DHT(
        start=True,
        host_maddrs=[f"/ip4/127.0.0.1/tcp/{args.port}"],
        identity_path=args.identity,
    )
    emit(event="ready", maddrs=[str(m) for m in dht.get_visible_maddrs()])
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        dht.shutdown()


def train(args):
    torch.manual_seed(0)
    true_w = torch.randn(32, 1)
    data_gen = torch.Generator().manual_seed(hash(args.name) % 2**31)

    model = torch.nn.Linear(32, 1)
    dht = hivemind.DHT(initial_peers=args.peers, start=True, client_mode=args.client)
    opt = hivemind.Optimizer(
        dht=dht,
        run_id=RUN_ID,
        params=model.parameters(),
        optimizer=lambda params: torch.optim.SGD(params, lr=0.05),
        target_batch_size=256,
        batch_size_per_step=16,
        matchmaking_time=3.0,
        averaging_timeout=10.0,
        client_mode=args.client,
        verbose=False,
    )
    opt.load_state_from_peers()
    emit(event="joined", name=args.name, epoch=opt.local_epoch)

    last_epoch = opt.local_epoch
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        x = torch.randn(16, 32, generator=data_gen)
        y = x @ true_w + 0.01 * torch.randn(16, 1, generator=data_gen)
        loss = torch.nn.functional.mse_loss(model(x), y)
        loss.backward()
        opt.step()
        opt.zero_grad()
        if opt.local_epoch != last_epoch:
            last_epoch = opt.local_epoch
            emit(event="epoch", name=args.name, epoch=last_epoch, loss=round(loss.item(), 5))
        time.sleep(0.02)  # simule un GPU plus lent pour laisser le temps de moyenner

    emit(event="done", name=args.name, epoch=opt.local_epoch)
    opt.shutdown()
    dht.shutdown()


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap")
    b.add_argument("--port", type=int, default=31337)
    b.add_argument("--identity", default="bootstrap.key")
    t = sub.add_parser("train")
    t.add_argument("--peers", nargs="+", required=True)
    t.add_argument("--name", required=True)
    t.add_argument("--seconds", type=float, default=90)
    t.add_argument("--client", action="store_true")
    args = parser.parse_args()
    {"bootstrap": bootstrap, "train": train}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
