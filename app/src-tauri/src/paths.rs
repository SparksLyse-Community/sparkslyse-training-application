//! Où vivent les fichiers de l'app.
//!
//! Linux : tout est dans le dossier de données de l'app (~/.local/share/tech.sparkslyse.training) :
//!   env/          environnement Python du worker
//!   data/         checkpoints, identité libp2p (passé au worker en --data-dir)
//!   settings.json réglages de l'app
//!
//! Windows : réglages côté Windows, environnement et données dans la distro WSL « SparksLyse ».

use std::path::{Path, PathBuf};

use tauri::{AppHandle, Manager};

pub const WSL_DISTRO: &str = "SparksLyse";
pub const WSL_ENV: &str = "/opt/sparkslyse/env";
pub const WSL_DATA: &str = "/var/lib/sparkslyse";

#[derive(Clone, Debug)]
pub struct Paths {
    pub app_data: PathBuf,
    pub resources: PathBuf,
}

impl Paths {
    pub fn new(app: &AppHandle) -> Self {
        let app_data = app.path().app_data_dir().expect("dossier de données introuvable");
        std::fs::create_dir_all(&app_data).ok();
        Self { app_data, resources: resource_root(app) }
    }

    pub fn settings(&self) -> PathBuf {
        self.app_data.join("settings.json")
    }

    pub fn env(&self) -> PathBuf {
        self.app_data.join("env")
    }

    pub fn data(&self) -> PathBuf {
        self.app_data.join("data")
    }

    pub fn worker_src(&self) -> PathBuf {
        self.resources.join("worker")
    }

    pub fn run_toml(&self) -> PathBuf {
        self.resources.join("run.toml")
    }

    /// Exécutable du worker dans l'environnement Linux.
    pub fn worker_bin(&self) -> PathBuf {
        self.env().join("bin").join("sparkslyse-worker")
    }

    pub fn install_stamp(&self) -> PathBuf {
        self.app_data.join("installed.json")
    }

    /// Dossier des checkpoints locaux, lisible depuis l'app sur les deux systèmes.
    pub fn checkpoints(&self, run_id: &str) -> PathBuf {
        if cfg!(windows) {
            PathBuf::from(format!(r"\\wsl.localhost\{WSL_DISTRO}{}", WSL_DATA.replace('/', r"\")))
                .join("checkpoints")
                .join(run_id)
        } else {
            self.data().join("checkpoints").join(run_id)
        }
    }

    /// Le binaire uv livré avec l'app, sinon celui du PATH (développement).
    pub fn uv(&self) -> PathBuf {
        let name = if cfg!(windows) { "uv.exe" } else { "uv" };
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                let bundled = dir.join(name);
                if bundled.is_file() {
                    return bundled;
                }
            }
        }
        PathBuf::from(name)
    }
}

/// En développement, les ressources sont lues directement dans le dépôt.
fn resource_root(app: &AppHandle) -> PathBuf {
    if cfg!(debug_assertions) {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
        if repo.join("run.toml").is_file() {
            return repo.canonicalize().unwrap_or(repo);
        }
    }
    app.path().resource_dir().expect("dossier des ressources introuvable")
}

/// Chemin Windows vers chemin vu depuis WSL : C:\Users\x → /mnt/c/Users/x
pub fn to_wsl_path(path: &Path) -> String {
    let s = path.to_string_lossy().replace('\\', "/");
    let s = s.trim_start_matches("//?/");
    if s.len() >= 2 && s.as_bytes()[1] == b':' {
        let drive = s[..1].to_lowercase();
        format!("/mnt/{drive}{}", &s[2..])
    } else {
        s.to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wsl_paths() {
        assert_eq!(to_wsl_path(Path::new(r"C:\Program Files\SparksLyse\run.toml")), "/mnt/c/Program Files/SparksLyse/run.toml");
        assert_eq!(to_wsl_path(Path::new(r"\\?\D:\x")), "/mnt/d/x");
        assert_eq!(to_wsl_path(Path::new("/home/a")), "/home/a");
    }
}
