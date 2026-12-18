// Faux backend pour l'aperçu navigateur : un essaim plausible en cours d'entraînement.
// Paramètres d'URL : ?install=missing|ready  ?theme=light  ?page=network|saves|settings
//                    ?status=training|paused|syncing|waiting|stopped  ?peers=0

import type { Backend } from "./backend";
import type { Checkpoint, GardienStatus, HistoryPoint, InstallProgress, Overview, Peer, Settings, WorkerEvent, WorkerState } from "./types";

const params = new URLSearchParams(location.search);
const now = () => Date.now() / 1000;

function lossAt(epoch: number, seed = 0): number {
  const noise = Math.sin(epoch * 12.9898 + seed * 78.233) * 0.5;
  return 2.55 + 7.95 * Math.exp(-epoch / 95) + 0.9 * Math.exp(-epoch / 900) + noise * 0.035;
}

const NAMES = ["Clémence", "noctambule", "Rémi", "atelier-gpu", "Inès", "", "Bastien", "mistral-du-sud", "Yanis"];
const DEVICES = ["NVIDIA GeForce RTX 4070", "NVIDIA GeForce RTX 3060", "NVIDIA GeForce RTX 3090", "NVIDIA RTX A4000"];

export function mockBackend(): Backend {
  let epoch = 1482;
  let samplesTotal = 12_480;
  let globalSamples = 1_920;
  const peerCount = Number(params.get("peers") ?? 7);
  const me = "QmMoiMoiMoiSparksLyse";
  const peers: Peer[] = Array.from({ length: peerCount }, (_, i) => ({
    peer_id: `QmPair${i}x${(i * 7919) % 1000}`,
    name: NAMES[i % NAMES.length],
    epoch,
    samples_per_second: [52, 31, 18, 44, 12, 26, 61, 9, 22][i % 9],
    samples_total: [48_200, 30_010, 9_400, 61_800, 4_100, 22_300, 80_400, 2_200, 15_000][i % 9],
    loss: lossAt(epoch, i),
    client_mode: i % 3 === 1,
    device: DEVICES[i % DEVICES.length],
  }));
  const status = params.get("status") ?? "training";

  let settings: Settings = {
    name: "Victor",
    vram_limit_gib: null,
    autostart: false,
    join_on_launch: true,
    client_mode: "auto",
    theme: (params.get("theme") as Settings["theme"]) ?? "dark",
  };
  let worker: WorkerState = {
    wanted: status !== "stopped",
    running: !["stopped", "waiting"].includes(status),
    paused: status === "paused",
    status,
    restarts: status === "waiting" ? 2 : 0,
    retry_in: status === "waiting" ? 20 : null,
    last_error: status === "waiting" ? "le worker s'est arrêté (code Some(1))" : null,
  };

  const workerHandlers: ((e: WorkerEvent) => void)[] = [];
  const stateHandlers: ((s: WorkerState) => void)[] = [];
  const installHandlers: ((p: InstallProgress) => void)[] = [];
  const emit = (e: WorkerEvent) => workerHandlers.forEach((h) => h(e));
  const setState = (patch: Partial<WorkerState>) => {
    worker = { ...worker, ...patch };
    stateHandlers.forEach((h) => h(worker));
  };

  const history: HistoryPoint[] = [];
  for (let e = 0; e <= epoch; e += e < 100 ? 2 : 6) {
    history.push({ time: now() - (epoch - e) * 95, epoch: e, loss: +lossAt(e).toFixed(4) });
  }

  const localCheckpoints: Checkpoint[] = [1480, 1470].map((e, i) => ({
    path: `ckpt-00${e}.pt`,
    epoch: e,
    saved_at: now() - 200 - i * 950,
    size_bytes: 4_093_000_000,
    loss: +lossAt(e).toFixed(4),
  }));

  function tick() {
    if (!worker.running || worker.paused) return;
    const sps = 38 + Math.sin(now() / 7) * 4;
    samplesTotal += Math.round(sps);
    globalSamples += Math.round(sps + peers.reduce((s, p) => s + p.samples_per_second, 0));
    if (globalSamples >= 4096) {
      globalSamples -= 4096;
      epoch += 1;
      peers.forEach((p, i) => ((p.epoch = epoch), (p.loss = lossAt(epoch, i))));
      history.push({ time: now(), epoch, loss: +lossAt(epoch).toFixed(4) });
      emit({ event: "epoch", time: now(), epoch, loss: +lossAt(epoch).toFixed(4), lr: 2.9e-4 });
    }
    emit({
      event: "metrics",
      time: now(),
      epoch,
      loss: +lossAt(epoch).toFixed(4),
      samples_per_second: +sps.toFixed(1),
      samples_total: samplesTotal,
      synchronized: true,
      global_epoch: epoch,
      global_samples: globalSamples,
      target_batch_size: 4096,
      peers_training: peers.length + 1,
    });
  }

  function emitPeers() {
    if (!worker.running) return;
    const mine: Peer = {
      peer_id: me,
      name: settings.name,
      epoch,
      samples_per_second: 38,
      samples_total: samplesTotal,
      loss: lossAt(epoch),
      client_mode: false,
      device: "NVIDIA GeForce RTX 4070",
    };
    emit({ event: "peers", time: now(), me, peers: [mine, ...peers], gardien: { epoch: epoch - 2, last_save: now() - 720, last_push: now() - 1900 } });
  }

  setInterval(tick, 1000);
  setInterval(emitPeers, 5000);
  setTimeout(() => {
    emitPeers();
    tick();
  }, 50);

  const overview = (): Overview => ({
    platform: "linux",
    install: (params.get("install") as Overview["install"]) ?? "ready",
    settings,
    worker,
    run: { id: "sparkslyse-336m-v1", status_url: "https://exemple/status.json", target_batch_size: 4096, total_epochs: 2400, seq_len: 512 },
    data_dir: "/home/victor/.local/share/tech.sparkslyse.training/data",
  });

  return {
    overview: async () => overview(),
    checkHardware: async () => {
      await new Promise((r) => setTimeout(r, 600));
      return {
        os: "linux",
        gpus: [{ name: "NVIDIA GeForce RTX 4070", vram_gib: 12 }],
        disk_free_gib: 132,
        ready: true,
        checks: [
          { id: "gpu", label: "Carte graphique", ok: true, detail: "NVIDIA GeForce RTX 4070, 12 Go" },
          { id: "disk", label: "Espace disque", ok: true, detail: "132 Go libres, 15 Go nécessaires" },
        ],
      };
    },
    install: async () => {
      const steps = ["Python 3.11", "PyTorch et worker"];
      const lines = [
        [0, "Téléchargement de Python 3.11"],
        [0, "Using CPython 3.11.17"],
        [1, "Téléchargement de PyTorch, environ 3 Go avec CUDA"],
        [1, "Downloading torch (2.4GiB)"],
        [1, "Downloaded nvidia-cudnn-cu12"],
        [1, "Installed 52 packages in 4.1s"],
      ] as const;
      for (const [index, detail] of lines) {
        installHandlers.forEach((h) => h({ steps, index, state: "running", detail }));
        await new Promise((r) => setTimeout(r, 900));
      }
      installHandlers.forEach((h) => h({ steps, index: 2, state: "done", detail: "Installation terminée" }));
      params.set("install", "ready");
    },
    saveSettings: async (s) => void (settings = s),
    join: async () => setState({ wanted: true, running: true, status: "training" }),
    leave: async () => {
      setState({ status: "stopping" });
      await new Promise((r) => setTimeout(r, 800));
      setState({ wanted: false, running: false, status: "stopped" });
    },
    pause: async () => setState({ paused: true, status: "paused" }),
    resume: async () => setState({ paused: false, status: "training" }),
    logs: async () => [
      "Dec 18 20:31:02.114 [INFO] Found peer with newer epoch (1482)",
      "Dec 18 20:31:04.902 [INFO] Downloading parameters from peer QmPair3x…",
      "Dec 18 20:31:05.311 [INFO] Finished downloading state in 0.409s",
      "Dec 18 20:31:20.017 [INFO] Catching up with collaboration step 1482",
    ],
    checkpoints: async () => localCheckpoints,
    gardienStatus: async (): Promise<GardienStatus> => ({
      run_id: "sparkslyse-336m-v1",
      epoch,
      loss: lossAt(epoch),
      peers,
      samples_per_second: 312,
      gardien: { epoch: epoch - 2, last_save: now() - 720, last_push: now() - 1900, hub_repo: "SparksLyse-Community/SparksLyse-336M-hivemind" },
      checkpoints: [1480, 1475, 1470, 1465, 1460].map((e, i) => ({
        path: `ckpt-00${e}.pt`,
        epoch: e,
        saved_at: now() - 720 - i * 480,
        size_bytes: 4_093_000_000,
        loss: +lossAt(e).toFixed(4),
      })),
      history,
    }),
    onWorker: (h) => void workerHandlers.push(h),
    onWorkerState: (h) => void stateHandlers.push(h),
    onInstall: (h) => void installHandlers.push(h),
    onLog: () => {},
  };
}
