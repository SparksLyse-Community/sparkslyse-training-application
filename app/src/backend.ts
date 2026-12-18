// Accès au cœur Rust de l'app. Hors de Tauri (aperçu dans un navigateur, captures),
// un faux backend simule un essaim pour pouvoir voir et tester chaque écran.

import type { Checkpoint, GardienStatus, Hardware, InstallProgress, Overview, Settings, WorkerEvent, WorkerState } from "./types";

type Handler<T> = (payload: T) => void;

export interface Backend {
  overview(): Promise<Overview>;
  checkHardware(): Promise<Hardware>;
  install(): Promise<void>;
  saveSettings(settings: Settings): Promise<void>;
  join(): Promise<void>;
  leave(): Promise<void>;
  pause(): Promise<void>;
  resume(): Promise<void>;
  logs(): Promise<string[]>;
  checkpoints(): Promise<Checkpoint[]>;
  gardienStatus(): Promise<GardienStatus | null>;
  onWorker(handler: Handler<WorkerEvent>): void;
  onWorkerState(handler: Handler<WorkerState>): void;
  onInstall(handler: Handler<InstallProgress>): void;
  onLog(handler: Handler<string>): void;
}

const inTauri = "__TAURI_INTERNALS__" in window;

async function tauriBackend(): Promise<Backend> {
  const { invoke } = await import("@tauri-apps/api/core");
  const { listen } = await import("@tauri-apps/api/event");
  return {
    overview: () => invoke("overview"),
    checkHardware: () => invoke("check_hardware"),
    install: () => invoke("install_environment"),
    saveSettings: (settings) => invoke("save_settings", { settings }),
    join: () => invoke("join"),
    leave: () => invoke("leave"),
    pause: () => invoke("pause"),
    resume: () => invoke("resume"),
    logs: () => invoke("logs"),
    checkpoints: () => invoke("checkpoints"),
    gardienStatus: () => invoke("gardien_status"),
    onWorker: (h) => void listen<WorkerEvent>("worker", (e) => h(e.payload)),
    onWorkerState: (h) => void listen<WorkerState>("worker-state", (e) => h(e.payload)),
    onInstall: (h) => void listen<InstallProgress>("install", (e) => h(e.payload)),
    onLog: (h) => void listen<string>("worker-log", (e) => h(e.payload)),
  };
}

export async function connect(): Promise<Backend> {
  if (inTauri) return tauriBackend();
  const { mockBackend } = await import("./mock");
  return mockBackend();
}
