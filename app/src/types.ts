export interface Settings {
  name: string;
  vram_limit_gib: number | null;
  autostart: boolean;
  join_on_launch: boolean;
  client_mode: "auto" | "on" | "off";
  theme: "dark" | "light";
}

export interface WorkerState {
  wanted: boolean;
  running: boolean;
  paused: boolean;
  status: string;
  restarts: number;
  retry_in: number | null;
  last_error: string | null;
}

export interface RunInfo {
  id: string;
  status_url: string;
  target_batch_size: number;
  total_epochs: number;
  seq_len: number;
}

export interface Overview {
  platform: string;
  install: "missing" | "outdated" | "ready";
  settings: Settings;
  worker: WorkerState;
  run: RunInfo;
  data_dir: string;
}

export interface Check {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
}

export interface Hardware {
  os: string;
  gpus: { name: string; vram_gib: number }[];
  disk_free_gib: number;
  checks: Check[];
  ready: boolean;
}

export interface InstallProgress {
  steps: string[];
  index: number;
  state: "running" | "done" | "error" | "reboot";
  detail: string;
}

export interface Peer {
  peer_id: string;
  name: string;
  epoch: number;
  samples_per_second: number;
  samples_total: number;
  loss: number | null;
  client_mode: boolean;
  device: string;
}

export interface Checkpoint {
  path: string;
  epoch: number;
  saved_at: number;
  size_bytes: number;
  loss: number | null;
}

export interface HistoryPoint {
  time: number;
  epoch: number;
  loss: number | null;
}

export interface GardienStatus {
  run_id: string;
  epoch: number;
  loss: number | null;
  peers: Peer[];
  samples_per_second: number;
  gardien: { epoch: number; last_save: number | null; last_push: number | null; hub_repo: string | null };
  checkpoints: Checkpoint[];
  history: HistoryPoint[];
}

/** Événements du worker (voir worker/sparkslyse_worker/protocol.py) */
export type WorkerEvent =
  | { event: "status"; time: number; state: string; epoch?: number; message?: string }
  | { event: "hardware"; time: number; device: string; name: string; vram_gib: number }
  | { event: "model"; time: number; preset: string; parameters: number; run_id: string }
  | { event: "synced"; time: number; source: string; epoch: number }
  | { event: "epoch"; time: number; epoch: number; loss: number; lr: number }
  | {
      event: "metrics";
      time: number;
      epoch: number;
      loss: number | null;
      samples_per_second: number;
      samples_total: number;
      synchronized: boolean;
      global_epoch: number;
      global_samples: number;
      target_batch_size: number;
      peers_training: number;
    }
  | { event: "peers"; time: number; me: string; peers: Peer[]; gardien: { epoch: number; last_save: number | null; last_push: number | null } | null }
  | ({ event: "checkpoint"; time: number; where: string } & Checkpoint)
  | { event: "log"; time: number; level: string; message: string };
