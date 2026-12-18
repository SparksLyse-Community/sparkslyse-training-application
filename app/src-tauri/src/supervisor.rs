//! Supervision du worker Python.
//!
//! L'app lance le worker, lit ses événements JSON sur stdout et les relaie à
//! l'interface (événement « worker »). Si le worker meurt alors que l'utilisateur
//! veut contribuer, l'app le relance après une attente qui double à chaque échec
//! (5 s, 10 s… jusqu'à 5 min). L'attente repart de zéro dès qu'il se synchronise.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter};

use crate::paths::{self, Paths};
use crate::proc::{kill_tree, own_group, quiet};
use crate::settings::Settings;

const BACKOFF_FIRST: u64 = 5;
const BACKOFF_MAX: u64 = 300;
const STOP_GRACE: Duration = Duration::from_secs(90);
const LOG_LINES: usize = 800;

#[derive(Clone, Serialize, Default)]
pub struct WorkerState {
    /// L'utilisateur veut contribuer
    pub wanted: bool,
    pub running: bool,
    pub paused: bool,
    /// Dernier état annoncé par le worker (starting, connecting, syncing, training…)
    pub status: String,
    pub restarts: u32,
    pub retry_in: Option<u64>,
    pub last_error: Option<String>,
}

#[derive(Default)]
struct Inner {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    generation: u64,
    state: WorkerState,
}

#[derive(Clone, Default)]
pub struct Supervisor {
    inner: Arc<Mutex<Inner>>,
    pub logs: Arc<Mutex<VecDeque<String>>>,
}

impl Supervisor {
    pub fn state(&self) -> WorkerState {
        self.inner.lock().unwrap().state.clone()
    }

    fn publish(&self, app: &AppHandle) {
        let _ = app.emit("worker-state", self.state());
    }

    pub fn start(&self, app: &AppHandle, paths: &Paths, settings: &Settings) -> Result<(), String> {
        {
            let mut inner = self.inner.lock().unwrap();
            if inner.child.is_some() {
                if !inner.state.wanted {
                    // stop() attend la fin du worker : le relancer maintenant ferait passer
                    // son arrêt volontaire pour une panne
                    return Err("arrêt en cours, réessaie dans quelques secondes".into());
                }
                return Ok(());
            }
            inner.state.wanted = true;
            inner.state.retry_in = None;
        }
        self.spawn(app, paths, settings)
    }

    fn command(paths: &Paths, settings: &Settings) -> Command {
        let name = settings.clean_name();
        let mut args: Vec<String> = Vec::new();
        if !name.is_empty() {
            args.extend(["--name".into(), name]);
        }
        if let Some(gib) = settings.vram_limit_gib {
            args.extend(["--vram-limit".into(), format!("{gib}")]);
        }
        // settings.json peut avoir été édité à la main : une valeur inconnue ferait
        // échouer le worker à chaque relance
        let client = match settings.client_mode.as_str() {
            "on" | "off" => settings.client_mode.clone(),
            _ => "auto".to_string(),
        };
        args.extend(["--client".into(), client]);

        let mut cmd = if cfg!(windows) {
            // --exec : pas de shell Linux, les arguments arrivent tels quels. Avec « -- »,
            // le shell redécouperait « …/SparksLyse Training/run.toml » sur l'espace.
            let mut cmd = Command::new("wsl.exe");
            cmd.args(["-d", paths::WSL_DISTRO, "--user", "root", "--exec"])
                .arg(format!("{}/bin/sparkslyse-worker", paths::WSL_ENV))
                .arg("--config")
                .arg(paths::to_wsl_path(&paths.run_toml()))
                .args(["--data-dir", paths::WSL_DATA]);
            cmd
        } else {
            let mut cmd = Command::new(paths.worker_bin());
            cmd.arg("--config").arg(paths.run_toml()).arg("--data-dir").arg(paths.data());
            cmd
        };
        cmd.args(args);
        cmd.env("PYTHONUNBUFFERED", "1").env("HF_HUB_DISABLE_PROGRESS_BARS", "1");
        cmd
    }

    fn spawn(&self, app: &AppHandle, paths: &Paths, settings: &Settings) -> Result<(), String> {
        let mut cmd = quiet(Self::command(paths, settings));
        cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
        own_group(&mut cmd);
        let mut child = cmd.spawn().map_err(|e| format!("impossible de lancer le worker : {e}"))?;
        let stdout = child.stdout.take().unwrap();
        let stderr = child.stderr.take().unwrap();
        let stdin = child.stdin.take();

        let generation = {
            let mut inner = self.inner.lock().unwrap();
            inner.generation += 1;
            inner.child = Some(child);
            inner.stdin = stdin;
            inner.state.running = true;
            inner.state.paused = false;
            inner.state.status = "starting".into();
            inner.state.last_error = None;
            inner.generation
        };
        self.publish(app);

        // stdout : événements JSON du worker
        let (me, handle) = (self.clone(), app.clone());
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                let Ok(event) = serde_json::from_str::<Value>(&line) else { continue };
                me.observe(&handle, &event);
                let _ = handle.emit("worker", event);
            }
        });

        // stderr : journal, gardé en mémoire pour l'écran Réglages
        let (logs, handle) = (self.logs.clone(), app.clone());
        std::thread::spawn(move || {
            for line in BufReader::new(stderr).lines().map_while(Result::ok) {
                if line.contains("FutureWarning") || line.trim() == "warnings.warn(" {
                    continue;
                }
                let mut logs = logs.lock().unwrap();
                logs.push_back(line.clone());
                while logs.len() > LOG_LINES {
                    logs.pop_front();
                }
                drop(logs);
                let _ = handle.emit("worker-log", line);
            }
        });

        // Surveillance de la fin du processus
        let (me, handle, paths, settings) = (self.clone(), app.clone(), paths.clone(), settings.clone());
        std::thread::spawn(move || me.watch(&handle, &paths, &settings, generation));
        Ok(())
    }

    fn observe(&self, app: &AppHandle, event: &Value) {
        let mut changed = false;
        {
            let mut inner = self.inner.lock().unwrap();
            match event["event"].as_str() {
                Some("status") => {
                    let status = event["state"].as_str().unwrap_or_default().to_string();
                    inner.state.paused = status == "paused";
                    if status == "error" {
                        inner.state.last_error = event["message"].as_str().map(str::to_string);
                    }
                    inner.state.status = status;
                    changed = true;
                }
                Some("synced") => {
                    inner.state.restarts = 0;
                    changed = true;
                }
                _ => {}
            }
        }
        if changed {
            self.publish(app);
        }
    }

    fn watch(&self, app: &AppHandle, paths: &Paths, settings: &Settings, generation: u64) {
        let code = loop {
            std::thread::sleep(Duration::from_millis(500));
            let mut inner = self.inner.lock().unwrap();
            if inner.generation != generation {
                return;
            }
            let Some(child) = inner.child.as_mut() else { return };
            if let Ok(Some(status)) = child.try_wait() {
                inner.child = None;
                inner.stdin = None;
                break status.code();
            }
        };

        let delay = {
            let mut inner = self.inner.lock().unwrap();
            inner.state.running = false;
            inner.state.paused = false;
            if !inner.state.wanted {
                inner.state.status = "stopped".into();
                None
            } else {
                inner.state.status = "waiting".into();
                if inner.state.last_error.is_none() {
                    inner.state.last_error = Some(format!("le worker s'est arrêté (code {code:?})"));
                }
                let delay = (BACKOFF_FIRST << inner.state.restarts.min(6)).min(BACKOFF_MAX);
                inner.state.restarts += 1;
                inner.state.retry_in = Some(delay);
                Some(delay)
            }
        };
        self.publish(app);

        let Some(delay) = delay else { return };
        let deadline = Instant::now() + Duration::from_secs(delay);
        while Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(500));
            let inner = self.inner.lock().unwrap();
            if !inner.state.wanted || inner.child.is_some() || inner.generation != generation {
                return;
            }
        }
        {
            let mut inner = self.inner.lock().unwrap();
            if !inner.state.wanted || inner.child.is_some() {
                return;
            }
            inner.state.retry_in = None;
        }
        if let Err(e) = self.spawn(app, paths, settings) {
            self.inner.lock().unwrap().state.last_error = Some(e);
            self.publish(app);
        }
    }

    pub fn send(&self, command: Value) -> Result<(), String> {
        let mut inner = self.inner.lock().unwrap();
        let stdin = inner.stdin.as_mut().ok_or("le worker ne tourne pas")?;
        writeln!(stdin, "{command}").and_then(|_| stdin.flush()).map_err(|e| e.to_string())
    }

    pub fn pause(&self) -> Result<(), String> {
        self.send(json!({"command": "pause"}))
    }

    pub fn resume(&self) -> Result<(), String> {
        self.send(json!({"command": "resume"}))
    }

    pub fn set_vram_limit(&self, gib: Option<f64>) -> Result<(), String> {
        self.send(json!({"command": "set_vram_limit", "gib": gib}))
    }

    /// Demande un arrêt propre (sauvegarde locale), puis tue le groupe après le délai de grâce.
    /// Bloquant : à appeler hors du fil de l'interface.
    pub fn stop(&self, app: &AppHandle) {
        let pid = {
            let mut inner = self.inner.lock().unwrap();
            inner.state.wanted = false;
            inner.state.retry_in = None;
            inner.state.status = "stopping".into();
            inner.child.as_ref().map(|c| c.id())
        };
        self.publish(app);
        let Some(pid) = pid else {
            self.inner.lock().unwrap().state.status = "stopped".into();
            self.publish(app);
            return;
        };
        let _ = self.send(json!({"command": "stop"}));
        let deadline = Instant::now() + STOP_GRACE;
        while Instant::now() < deadline {
            if self.inner.lock().unwrap().child.is_none() {
                return;
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        kill_tree(pid);
        if cfg!(windows) {
            // tuer wsl.exe ne tue pas le processus Linux
            let _ = quiet(Command::new("wsl.exe"))
                .args(["-d", paths::WSL_DISTRO, "--user", "root", "--exec", "/usr/bin/pkill", "-KILL", "-f", "sparkslyse-worker"])
                .output();
        }
    }
}
