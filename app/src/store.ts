// État de l'interface, alimenté par les événements du worker et le gardien.

import type { Backend } from "./backend";
import type { Checkpoint, GardienStatus, Hardware, HistoryPoint, InstallProgress, Overview, Peer, WorkerEvent } from "./types";

type Metrics = Extract<WorkerEvent, { event: "metrics" }>;

export interface Store {
  backend: Backend;
  overview: Overview;
  hardware: Hardware | null;
  install: InstallProgress | null;
  metrics: Metrics | null;
  peers: Peer[];
  me: string | null;
  gardien: GardienStatus | null;
  gardienLive: { epoch: number; last_save: number | null; last_push: number | null } | null;
  localHistory: HistoryPoint[];
  localCheckpoints: Checkpoint[];
  lastLocalSave: Checkpoint | null;
  logs: string[];
  lastEpochAt: number | null;
}

const listeners = new Set<() => void>();
let scheduled = false;

export function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Regroupe les changements d'un même tour en un seul rendu. */
export function changed() {
  if (scheduled) return;
  scheduled = true;
  requestAnimationFrame(() => {
    scheduled = false;
    listeners.forEach((fn) => fn());
  });
}

const HISTORY_KEY = (run: string) => `sparkslyse.history.${run}`;

export async function createStore(backend: Backend): Promise<Store> {
  const overview = await backend.overview();
  const saved = localStorage.getItem(HISTORY_KEY(overview.run.id));
  const store: Store = {
    backend,
    overview,
    hardware: null,
    install: null,
    metrics: null,
    peers: [],
    me: null,
    gardien: null,
    gardienLive: null,
    localHistory: saved ? JSON.parse(saved) : [],
    localCheckpoints: [],
    lastLocalSave: null,
    logs: [],
    lastEpochAt: null,
  };

  backend.onWorker((event) => {
    switch (event.event) {
      case "metrics":
        store.metrics = event;
        break;
      case "peers":
        store.peers = event.peers;
        store.me = event.me;
        store.gardienLive = event.gardien;
        break;
      case "epoch":
        store.lastEpochAt = event.time;
        store.localHistory.push({ time: event.time, epoch: event.epoch, loss: event.loss });
        store.localHistory = store.localHistory.slice(-4000);
        localStorage.setItem(HISTORY_KEY(store.overview.run.id), JSON.stringify(store.localHistory));
        break;
      case "checkpoint":
        store.lastLocalSave = event;
        void refreshCheckpoints(store);
        break;
      case "status":
        store.overview.worker.status = event.state;
        break;
    }
    changed();
  });
  backend.onWorkerState((state) => {
    store.overview.worker = state;
    if (!state.running) store.peers = store.peers.filter((p) => p.peer_id !== store.me);
    changed();
  });
  backend.onInstall((progress) => {
    store.install = progress;
    changed();
  });
  backend.onLog((line) => {
    store.logs.push(line);
    if (store.logs.length > 800) store.logs.shift();
  });

  void refreshCheckpoints(store);
  void refreshGardien(store);
  setInterval(() => void refreshGardien(store), 60_000);
  store.logs = await backend.logs();
  return store;
}

export async function refreshCheckpoints(store: Store) {
  store.localCheckpoints = await store.backend.checkpoints();
  if (!store.lastLocalSave && store.localCheckpoints.length) store.lastLocalSave = store.localCheckpoints[0];
  changed();
}

export async function refreshGardien(store: Store) {
  const status = await store.backend.gardienStatus();
  if (status) {
    store.gardien = status;
    changed();
  }
}

export async function refreshOverview(store: Store) {
  store.overview = await store.backend.overview();
  changed();
}

/** Historique de loss : celui du gardien (tout le run) sinon celui vu par ce PC. */
export function history(store: Store): HistoryPoint[] {
  const remote = store.gardien?.history ?? [];
  return remote.length >= 2 ? remote : store.localHistory;
}

export type Glyph = "on" | "sync" | "off";

export function workerStatus(store: Store): { text: string; sub: string; glyph: Glyph } {
  const w = store.overview.worker;
  const epoch = store.metrics?.epoch;
  const epochText = epoch != null ? `Époque ${epoch.toLocaleString("fr-FR")}` : "";
  switch (w.status) {
    case "training":
      return { text: "En entraînement", sub: epochText, glyph: "on" };
    case "starting":
      return { text: "Démarrage", sub: "Chargement du modèle", glyph: "sync" };
    case "connecting":
      return { text: "Connexion au réseau", sub: "Recherche des autres pairs", glyph: "sync" };
    case "syncing":
      return { text: "Synchronisation", sub: "Téléchargement de l'état du modèle", glyph: "sync" };
    case "paused":
      return { text: "En pause", sub: epochText, glyph: "off" };
    case "stopping":
      return { text: "Arrêt en cours", sub: "Sauvegarde locale", glyph: "sync" };
    case "waiting":
      return { text: "Déconnecté", sub: w.retry_in ? `Nouvelle tentative dans ${w.retry_in} s` : "Nouvelle tentative bientôt", glyph: "off" };
    case "error":
      return { text: "Erreur", sub: w.last_error ?? "", glyph: "off" };
    default:
      return { text: "Hors du réseau", sub: "Tu ne contribues pas", glyph: "off" };
  }
}
