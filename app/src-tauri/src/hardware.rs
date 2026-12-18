//! Ce que l'écran « Rejoindre » vérifie avant l'installation.

use std::path::Path;
use std::process::Command;

use serde::Serialize;

use crate::proc::quiet;

/// Gabarit 336M : en dessous, l'app prévient que l'entraînement sera lent ou impossible.
pub const MIN_VRAM_GIB: f64 = 6.0;
/// Environnement Python + PyTorch CUDA + deux checkpoints locaux
pub const MIN_DISK_GIB: f64 = 15.0;

#[derive(Clone, Debug, Serialize)]
pub struct Gpu {
    pub name: String,
    pub vram_gib: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct Check {
    pub id: &'static str,
    pub label: String,
    pub ok: bool,
    pub detail: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct Hardware {
    pub os: &'static str,
    pub gpus: Vec<Gpu>,
    pub disk_free_gib: f64,
    pub checks: Vec<Check>,
    pub ready: bool,
}

pub fn nvidia_gpus() -> Vec<Gpu> {
    let output = quiet(Command::new("nvidia-smi"))
        .args(["--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        .output();
    let Ok(output) = output else { return vec![] };
    if !output.status.success() {
        return vec![];
    }
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .filter_map(|line| {
            let (name, mib) = line.rsplit_once(',')?;
            let mib: f64 = mib.trim().parse().ok()?;
            Some(Gpu { name: name.trim().to_string(), vram_gib: (mib / 1024.0 * 10.0).round() / 10.0 })
        })
        .collect()
}

fn disk_free_gib(dir: &Path) -> f64 {
    fs4::available_space(dir).map(|b| (b as f64 / (1u64 << 30) as f64 * 10.0).round() / 10.0).unwrap_or(0.0)
}

pub fn detect(data_dir: &Path, wsl_ready: Option<bool>) -> Hardware {
    let gpus = nvidia_gpus();
    let disk = disk_free_gib(data_dir);
    let mut checks = Vec::new();

    let best = gpus.iter().map(|g| g.vram_gib).fold(0.0, f64::max);
    checks.push(match gpus.first() {
        Some(gpu) => Check {
            id: "gpu",
            label: "Carte graphique".into(),
            ok: best >= MIN_VRAM_GIB,
            detail: if best >= MIN_VRAM_GIB {
                format!("{}, {:.0} Go", gpu.name, gpu.vram_gib)
            } else {
                format!("{}, {:.0} Go : il en faut {:.0} au minimum", gpu.name, gpu.vram_gib, MIN_VRAM_GIB)
            },
        },
        None => Check {
            id: "gpu",
            label: "Carte graphique".into(),
            ok: false,
            detail: "Aucune carte NVIDIA détectée. Les cartes AMD (ROCm) ne sont pas encore prises en charge".into(),
        },
    });
    checks.push(Check {
        id: "disk",
        label: "Espace disque".into(),
        ok: disk >= MIN_DISK_GIB,
        detail: format!("{disk:.0} Go libres, {MIN_DISK_GIB:.0} Go nécessaires"),
    });
    if let Some(ready) = wsl_ready {
        checks.push(Check {
            id: "wsl",
            label: "WSL 2".into(),
            ok: ready,
            detail: if ready { "Installé".into() } else { "Sera installé, un redémarrage peut être demandé".into() },
        });
    }

    // WSL manquant n'empêche pas de continuer : l'installation s'en charge
    let ready = checks.iter().filter(|c| c.id != "wsl").all(|c| c.ok);
    Hardware { os: std::env::consts::OS, gpus, disk_free_gib: disk, checks, ready }
}
