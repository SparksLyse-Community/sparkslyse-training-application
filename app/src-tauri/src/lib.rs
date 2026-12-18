mod hardware;
mod install;
mod paths;
mod proc;
mod settings;
mod supervisor;

use std::sync::Mutex;

use serde::Serialize;
use serde_json::Value;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};

use paths::Paths;
use settings::Settings;
use supervisor::{Supervisor, WorkerState};

struct AppState {
    paths: Paths,
    settings: Mutex<Settings>,
    supervisor: Supervisor,
    run: RunInfo,
}

#[derive(Clone, Serialize)]
struct RunInfo {
    id: String,
    status_url: String,
    target_batch_size: u64,
    total_epochs: u64,
    seq_len: u64,
}

impl RunInfo {
    fn load(paths: &Paths) -> Self {
        let value: toml::Value = std::fs::read_to_string(paths.run_toml())
            .ok()
            .and_then(|s| s.parse().ok())
            .unwrap_or(toml::Value::Table(Default::default()));
        let get = |section: &str, key: &str| value.get(section).and_then(|s| s.get(key)).cloned();
        Self {
            id: get("run", "id").and_then(|v| v.as_str().map(str::to_string)).unwrap_or_default(),
            status_url: get("app", "status_url").and_then(|v| v.as_str().map(str::to_string)).unwrap_or_default(),
            target_batch_size: get("optim", "target_batch_size").and_then(|v| v.as_integer()).unwrap_or(4096) as u64,
            total_epochs: get("optim", "total_epochs").and_then(|v| v.as_integer()).unwrap_or(2400) as u64,
            seq_len: get("data", "seq_len").and_then(|v| v.as_integer()).unwrap_or(512) as u64,
        }
    }
}

#[derive(Serialize)]
struct Overview {
    platform: &'static str,
    install: &'static str,
    settings: Settings,
    worker: WorkerState,
    run: RunInfo,
    data_dir: String,
}

#[tauri::command]
fn overview(state: State<AppState>) -> Overview {
    let data_dir = if cfg!(windows) {
        format!(r"\\wsl.localhost\{}{}", paths::WSL_DISTRO, paths::WSL_DATA.replace('/', r"\"))
    } else {
        state.paths.data().display().to_string()
    };
    Overview {
        platform: std::env::consts::OS,
        install: install::status(&state.paths),
        settings: state.settings.lock().unwrap().clone(),
        worker: state.supervisor.state(),
        run: state.run.clone(),
        data_dir,
    }
}

#[tauri::command]
async fn check_hardware(app: AppHandle) -> hardware::Hardware {
    let state = app.state::<AppState>();
    let wsl = if cfg!(windows) { Some(install::wsl_ready()) } else { None };
    hardware::detect(&state.paths.app_data, wsl)
}

#[tauri::command]
async fn install_environment(app: AppHandle) -> Result<(), String> {
    let paths = app.state::<AppState>().paths.clone();
    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || install::run(&handle, &paths))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn save_settings(app: AppHandle, state: State<AppState>, settings: Settings) -> Result<(), String> {
    let previous = state.settings.lock().unwrap().clone();
    settings.save(&state.paths.settings()).map_err(|e| e.to_string())?;
    if settings.autostart != previous.autostart {
        let launcher = app.autolaunch();
        let result = if settings.autostart { launcher.enable() } else { launcher.disable() };
        result.map_err(|e| format!("lancement au démarrage : {e}"))?;
    }
    if settings.vram_limit_gib != previous.vram_limit_gib && state.supervisor.state().running {
        let _ = state.supervisor.set_vram_limit(settings.vram_limit_gib);
    }
    *state.settings.lock().unwrap() = settings;
    Ok(())
}

#[tauri::command]
fn join(app: AppHandle, state: State<AppState>) -> Result<(), String> {
    if install::status(&state.paths) != "ready" {
        return Err("l'environnement n'est pas installé".into());
    }
    let settings = state.settings.lock().unwrap().clone();
    state.supervisor.start(&app, &state.paths, &settings)
}

#[tauri::command]
async fn leave(app: AppHandle) {
    let supervisor = app.state::<AppState>().supervisor.clone();
    let handle = app.clone();
    let _ = tauri::async_runtime::spawn_blocking(move || supervisor.stop(&handle)).await;
}

#[tauri::command]
fn pause(state: State<AppState>) -> Result<(), String> {
    state.supervisor.pause()
}

#[tauri::command]
fn resume(state: State<AppState>) -> Result<(), String> {
    state.supervisor.resume()
}

#[tauri::command]
fn logs(state: State<AppState>) -> Vec<String> {
    state.supervisor.logs.lock().unwrap().iter().cloned().collect()
}

/// Résumés des checkpoints locaux (fichiers ckpt-*.json écrits par le worker).
#[tauri::command]
async fn checkpoints(app: AppHandle) -> Vec<Value> {
    let state = app.state::<AppState>();
    let dir = state.paths.checkpoints(&state.run.id);
    let mut found: Vec<Value> = std::fs::read_dir(dir)
        .map(|entries| {
            entries
                .filter_map(|e| e.ok())
                .filter(|e| e.file_name().to_string_lossy().starts_with("ckpt-") && e.file_name().to_string_lossy().ends_with(".json"))
                .filter_map(|e| std::fs::read_to_string(e.path()).ok())
                .filter_map(|s| serde_json::from_str(&s).ok())
                .collect()
        })
        .unwrap_or_default();
    found.sort_by_key(|v| std::cmp::Reverse(v["epoch"].as_i64().unwrap_or(0)));
    found
}

/// /status.json du gardien : courbe de loss et sauvegardes de tout le run.
#[tauri::command]
async fn gardien_status(app: AppHandle) -> Option<Value> {
    let url = app.state::<AppState>().run.status_url.clone();
    if url.is_empty() {
        return None;
    }
    tauri::async_runtime::spawn_blocking(move || {
        ureq::get(&url).timeout(std::time::Duration::from_secs(8)).call().ok()?.into_json::<Value>().ok()
    })
    .await
    .ok()
    .flatten()
}

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// Quitter : le worker sauvegarde avant que l'app ne se ferme.
fn quit(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.hide();
    }
    let handle = app.clone();
    std::thread::spawn(move || {
        handle.state::<AppState>().supervisor.stop(&handle);
        handle.exit(0);
    });
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Ouvrir SparksLyse Training", true, None::<&str>)?;
    let pause = MenuItem::with_id(app, "pause", "Mettre en pause", true, None::<&str>)?;
    let resume = MenuItem::with_id(app, "resume", "Reprendre", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "Quitter", true, None::<&str>)?;
    let separator = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(app, &[&open, &separator, &pause, &resume, &separator, &quit_item])?;
    TrayIconBuilder::with_id("main")
        .icon(app.default_window_icon().cloned().expect("icône manquante"))
        .tooltip("SparksLyse Training")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show_main(app),
            "pause" => {
                let _ = app.state::<AppState>().supervisor.pause();
            }
            "resume" => {
                let _ = app.state::<AppState>().supervisor.resume();
            }
            "quit" => quit(app),
            _ => {}
        })
        .build(app)?;
    Ok(())
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| show_main(app)))
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec!["--hidden"])))
        .setup(|app| {
            let handle = app.handle().clone();
            let paths = Paths::new(&handle);
            let settings = Settings::load(&paths.settings());
            let run = RunInfo::load(&paths);
            let ready = install::status(&paths) == "ready";
            let join_now = ready && settings.join_on_launch;
            app.manage(AppState { paths, settings: Mutex::new(settings), supervisor: Supervisor::default(), run });

            if let Err(e) = build_tray(&handle) {
                // Sans zone de notification (certains bureaux Linux), l'app reste utilisable
                eprintln!("zone de notification indisponible : {e}");
            }
            if std::env::args().any(|a| a == "--hidden") {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.hide();
                }
            }
            if join_now {
                let state = handle.state::<AppState>();
                let settings = state.settings.lock().unwrap().clone();
                if let Err(e) = state.supervisor.start(&handle, &state.paths, &settings) {
                    let _ = handle.emit("worker-log", e);
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            // Fermer la fenêtre garde l'entraînement en cours, dans la zone de notification
            if let WindowEvent::CloseRequested { api, .. } = event {
                let state = window.state::<AppState>();
                if state.supervisor.state().running {
                    let _ = window.hide();
                    api.prevent_close();
                } else {
                    quit(window.app_handle());
                    api.prevent_close();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            overview,
            check_hardware,
            install_environment,
            save_settings,
            join,
            leave,
            pause,
            resume,
            logs,
            checkpoints,
            gardien_status
        ])
        .run(tauri::generate_context!())
        .expect("erreur au lancement de l'app");
}
