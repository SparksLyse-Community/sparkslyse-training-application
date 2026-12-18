//! Réglages de l'app, dans settings.json.

use std::path::Path;

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    /// Pseudo montré aux autres contributeurs, vide = anonyme
    pub name: String,
    /// Plafond de VRAM en Gio, None = toute la carte
    pub vram_limit_gib: Option<f64>,
    /// Lancer l'app (cachée) à l'ouverture de session
    pub autostart: bool,
    /// Rejoindre l'entraînement dès l'ouverture de l'app
    pub join_on_launch: bool,
    /// "auto", "on" ou "off" : passer par un relais (client_mode)
    pub client_mode: String,
    /// Thème "dark" ou "light"
    pub theme: String,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            name: String::new(),
            vram_limit_gib: None,
            autostart: false,
            join_on_launch: true,
            client_mode: "auto".into(),
            theme: "dark".into(),
        }
    }
}

impl Settings {
    pub fn load(path: &Path) -> Self {
        std::fs::read_to_string(path)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        let tmp = path.with_extension("json.tmp");
        std::fs::write(&tmp, serde_json::to_vec_pretty(self)?)?;
        std::fs::rename(tmp, path)
    }

    /// Le pseudo part dans la DHT : on le borne et on retire les caractères de contrôle.
    pub fn clean_name(&self) -> String {
        self.name.chars().filter(|c| !c.is_control()).take(32).collect::<String>().trim().to_string()
    }
}
