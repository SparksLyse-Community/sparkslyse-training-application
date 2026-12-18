//! Installation de l'environnement du worker au premier lancement.
//!
//! Linux : uv crée un Python 3.11 et un environnement dans le dossier de l'app, puis
//! installe le worker avec le PyTorch qui correspond au pilote (`--torch-backend auto`).
//!
//! Windows : même chose, mais dans une distro WSL 2 dédiée, importée depuis le rootfs
//! publié par la CI (voir wsl/).

use std::process::Command;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter};

use crate::paths::{self, Paths};
use crate::proc::{quiet, run_streaming};

#[derive(Clone, Serialize)]
pub struct Progress {
    pub steps: Vec<&'static str>,
    pub index: usize,
    /// "running", "done", "error" ou "reboot"
    pub state: &'static str,
    pub detail: String,
}

#[derive(Serialize, Deserialize, PartialEq, Debug)]
pub struct Stamp {
    pub worker_version: String,
    pub platform: String,
}

pub fn worker_version(paths: &Paths) -> String {
    let pyproject = std::fs::read_to_string(paths.worker_src().join("pyproject.toml")).unwrap_or_default();
    let init = std::fs::read_to_string(paths.worker_src().join("sparkslyse_worker").join("__init__.py")).unwrap_or_default();
    // Le contenu exact compte, pas seulement le numéro : une correction du worker
    // livrée avec une nouvelle version de l'app doit être réinstallée.
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in pyproject.bytes().chain(init.bytes()).chain(sources_digest(paths).bytes()) {
        hash = (hash ^ byte as u64).wrapping_mul(0x0100_0000_01b3);
    }
    format!("{hash:016x}")
}

fn sources_digest(paths: &Paths) -> String {
    let dir = paths.worker_src().join("sparkslyse_worker");
    let mut files: Vec<_> = std::fs::read_dir(dir)
        .map(|it| it.filter_map(|e| e.ok()).map(|e| e.path()).filter(|p| p.extension().is_some_and(|x| x == "py")).collect())
        .unwrap_or_default();
    files.sort();
    files.iter().map(|p| std::fs::read_to_string(p).unwrap_or_default()).collect::<Vec<_>>().join("\0")
}

/// "missing" : rien d'installé, "outdated" : environnement présent mais worker à mettre à jour, "ready"
pub fn status(paths: &Paths) -> &'static str {
    let stamp: Option<Stamp> =
        std::fs::read_to_string(paths.install_stamp()).ok().and_then(|s| serde_json::from_str(&s).ok());
    let env_present = if cfg!(windows) { wsl_has_distro() } else { paths.worker_bin().is_file() };
    match stamp {
        _ if !env_present => "missing",
        Some(s) if s.worker_version == worker_version(paths) => "ready",
        _ => "outdated",
    }
}

fn uv_env(cmd: &mut Command, paths: &Paths) {
    // Tout reste dans le dossier de l'app : désinstaller l'app libère tout
    cmd.env("UV_PYTHON_INSTALL_DIR", paths.app_data.join("python"))
        .env("UV_CACHE_DIR", paths.app_data.join("cache"))
        .env("UV_NO_PROGRESS", "0");
}

pub fn run(app: &AppHandle, paths: &Paths) -> Result<(), String> {
    let only_update = status(paths) == "outdated";
    let steps: Vec<&'static str> = if cfg!(windows) {
        vec!["WSL 2", "Distribution SparksLyse", "Python 3.11", "PyTorch et worker"]
    } else {
        vec!["Python 3.11", "PyTorch et worker"]
    };
    let emit = |index: usize, state: &'static str, detail: String| {
        let _ = app.emit("install", Progress { steps: steps.clone(), index, state, detail });
    };

    let result = if cfg!(windows) { install_wsl(paths, only_update, &emit) } else { install_linux(paths, only_update, &emit) };
    match result {
        Ok(()) => {
            let stamp = Stamp { worker_version: worker_version(paths), platform: std::env::consts::OS.into() };
            std::fs::write(paths.install_stamp(), serde_json::to_vec(&stamp).unwrap()).map_err(|e| e.to_string())?;
            emit(steps.len(), "done", "Installation terminée".into());
            Ok(())
        }
        Err(e) if e == "reboot" => {
            emit(0, "reboot", "WSL 2 vient d'être installé. Redémarre Windows puis relance l'app".into());
            Err(e)
        }
        Err(e) => {
            emit(0, "error", e.clone());
            Err(e)
        }
    }
}

fn install_linux(paths: &Paths, only_update: bool, emit: &dyn Fn(usize, &'static str, String)) -> Result<(), String> {
    if !only_update {
        emit(0, "running", "Téléchargement de Python 3.11".into());
        let mut cmd = Command::new(paths.uv());
        cmd.args(["venv", "--python", "3.11", "--clear"]).arg(paths.env());
        uv_env(&mut cmd, paths);
        run_streaming(cmd, |line| emit(0, "running", line.to_string()))?;
    }

    emit(1, "running", "Téléchargement de PyTorch, environ 3 Go avec CUDA".into());
    let mut cmd = Command::new(paths.uv());
    cmd.args(["pip", "install", "--python"])
        .arg(paths.env().join("bin").join("python"))
        .args(["--torch-backend", "auto", "--reinstall-package", "sparkslyse-worker"])
        .arg(paths.worker_src());
    uv_env(&mut cmd, paths);
    run_streaming(cmd, |line| emit(1, "running", line.to_string()))
}

// ---------------------------------------------------------------------- Windows

fn wsl(args: &[&str]) -> Command {
    let mut cmd = quiet(Command::new("wsl.exe"));
    cmd.args(args);
    cmd
}

pub fn wsl_ready() -> bool {
    wsl(&["--status"]).output().map(|o| o.status.success()).unwrap_or(false)
}

pub fn wsl_has_distro() -> bool {
    wsl(&["--list", "--quiet"])
        .output()
        .map(|o| crate::proc::decode(&o.stdout).lines().any(|l| l.trim() == paths::WSL_DISTRO))
        .unwrap_or(false)
}

/// Commande dans la distro, sans shell Linux (--exec) : les chemins avec espaces passent intacts.
fn in_distro(args: &[&str]) -> Command {
    let mut all = vec!["-d", paths::WSL_DISTRO, "--user", "root", "--exec"];
    all.extend_from_slice(args);
    wsl(&all)
}

fn rootfs_url(paths: &Paths) -> Result<String, String> {
    let raw = std::fs::read_to_string(paths.run_toml()).map_err(|e| e.to_string())?;
    let value: toml::Value = raw.parse().map_err(|e: toml::de::Error| e.to_string())?;
    value
        .get("app")
        .and_then(|a| a.get("rootfs_url"))
        .and_then(|u| u.as_str())
        .filter(|u| !u.is_empty())
        .map(str::to_string)
        .ok_or_else(|| "run.toml : [app].rootfs_url manquant".into())
}

fn download(url: &str, dest: &std::path::Path, emit: &dyn Fn(usize, &'static str, String)) -> Result<(), String> {
    let response = ureq::get(url).call().map_err(|e| format!("téléchargement impossible : {e}"))?;
    let total: Option<u64> = response.header("Content-Length").and_then(|v| v.parse().ok());
    let tmp = dest.with_extension("part");
    let mut file = std::fs::File::create(&tmp).map_err(|e| e.to_string())?;
    let mut reader = response.into_reader();
    let mut buf = vec![0u8; 1 << 20];
    let mut done: u64 = 0;
    let mut last = std::time::Instant::now();
    loop {
        let n = std::io::Read::read(&mut reader, &mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        std::io::Write::write_all(&mut file, &buf[..n]).map_err(|e| e.to_string())?;
        done += n as u64;
        if last.elapsed().as_millis() > 300 {
            last = std::time::Instant::now();
            let mib = done as f64 / 1048576.0;
            emit(1, "running", match total {
                Some(t) => format!("Distribution : {mib:.0} / {:.0} Mo", t as f64 / 1048576.0),
                None => format!("Distribution : {mib:.0} Mo"),
            });
        }
    }
    std::fs::rename(tmp, dest).map_err(|e| e.to_string())
}

fn install_wsl(paths: &Paths, only_update: bool, emit: &dyn Fn(usize, &'static str, String)) -> Result<(), String> {
    if !only_update {
        emit(0, "running", "Vérification de WSL 2".into());
        if !wsl_ready() {
            emit(0, "running", "Installation de WSL 2, Windows va demander une autorisation".into());
            run_streaming(wsl(&["--install", "--no-distribution"]), |l| emit(0, "running", l.to_string()))?;
            return Err("reboot".into());
        }

        if !wsl_has_distro() {
            let tar = paths.app_data.join("sparkslyse-rootfs.tar.gz");
            if !tar.is_file() {
                download(&rootfs_url(paths)?, &tar, emit)?;
            }
            emit(1, "running", "Import de la distribution".into());
            let target = paths.app_data.join("wsl");
            std::fs::create_dir_all(&target).map_err(|e| e.to_string())?;
            let mut cmd = wsl(&["--import", paths::WSL_DISTRO]);
            cmd.arg(&target).arg(&tar).args(["--version", "2"]);
            run_streaming(cmd, |l| emit(1, "running", l.to_string()))?;
            let _ = std::fs::remove_file(&tar);
        }

        emit(2, "running", "Préparation de Python 3.11".into());
        run_streaming(in_distro(&["/usr/local/bin/uv", "venv", "--cache-dir", "/var/cache/uv", "--python", "/usr/local/bin/python3.11", "--clear", paths::WSL_ENV]), |l| {
            emit(2, "running", l.to_string())
        })?;
    }

    emit(3, "running", "Téléchargement de PyTorch, environ 3 Go avec CUDA".into());
    let src = paths::to_wsl_path(&paths.worker_src());
    let python = format!("{}/bin/python", paths::WSL_ENV);
    run_streaming(
        in_distro(&[
            "/usr/local/bin/uv", "pip", "install", "--cache-dir", "/var/cache/uv", "--python", &python, "--torch-backend", "auto",
            "--reinstall-package", "sparkslyse-worker", &src,
        ]),
        |l| emit(3, "running", l.to_string()),
    )
}
