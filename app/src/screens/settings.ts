// Réglages : pseudo, VRAM, démarrage, réseau, thème, journal.

import { escapeHtml } from "../format";
import { applyTheme } from "../theme";
import type { Store } from "../store";
import type { Settings } from "../types";
import type { Screen } from "./screen";

const VRAM = [null, 6, 8, 12, 16, 24];

export function mountSettings(root: HTMLElement, store: Store): Screen {
  const s = store.overview.settings;
  const gpus = store.hardware?.gpus ?? [];
  root.innerHTML = `
    <div class="page">
      <header class="page-head">
        <div>
          <h1>Réglages</h1>
          <p data-ref="saved">Enregistrés automatiquement</p>
        </div>
      </header>

      <form class="form" data-ref="form" autocomplete="off">
        <label class="field">
          <div><div class="field-label">Pseudo</div><div class="field-help">Visible par les autres contributeurs. Laisse vide pour rester anonyme</div></div>
          <input class="input" name="name" maxlength="32" value="${escapeHtml(s.name)}" placeholder="Anonyme" />
        </label>
        <label class="field">
          <div><div class="field-label">Mémoire graphique</div><div class="field-help">${gpus[0] ? escapeHtml(`${gpus[0].name}, ${gpus[0].vram_gib} Go`) : "Plafond de VRAM utilisé par l'entraînement"}</div></div>
          <select class="select" name="vram">
            ${VRAM.map((v) => `<option value="${v ?? ""}" ${v === s.vram_limit_gib ? "selected" : ""}>${v ? `${v} Go au plus` : "Toute la carte"}</option>`).join("")}
          </select>
        </label>
        <div class="field">
          <div><div class="field-label">Lancer à l'ouverture de session</div><div class="field-help">L'app démarre cachée dans la zone de notification</div></div>
          <button type="button" class="toggle" role="switch" name="autostart" aria-checked="${s.autostart}" aria-label="Lancer à l'ouverture de session"></button>
        </div>
        <div class="field">
          <div><div class="field-label">Rejoindre à l'ouverture</div><div class="field-help">Reprendre l'entraînement dès que l'app s'ouvre</div></div>
          <button type="button" class="toggle" role="switch" name="join_on_launch" aria-checked="${s.join_on_launch}" aria-label="Rejoindre à l'ouverture"></button>
        </div>
        <label class="field">
          <div><div class="field-label">Connexion</div><div class="field-help">Appliqué au prochain lancement du worker</div></div>
          <select class="select" name="client_mode">
            <option value="auto" ${s.client_mode === "auto" ? "selected" : ""}>Automatique</option>
            <option value="on" ${s.client_mode === "on" ? "selected" : ""}>Toujours passer par un relais</option>
            <option value="off" ${s.client_mode === "off" ? "selected" : ""}>Connexion directe</option>
          </select>
        </label>
        <label class="field">
          <div><div class="field-label">Thème</div></div>
          <select class="select" name="theme">
            <option value="dark" ${s.theme === "dark" ? "selected" : ""}>Sombre</option>
            <option value="light" ${s.theme === "light" ? "selected" : ""}>Clair</option>
          </select>
        </label>
        <div class="field">
          <div><div class="field-label">Données</div><div class="field-help">Checkpoints locaux et identité réseau</div></div>
          <div class="path">${escapeHtml(store.overview.data_dir)}</div>
        </div>
      </form>

      <section class="card" style="max-width:760px">
        <div class="card-head"><h2>Journal du worker</h2><span class="muted" data-ref="log-count"></span></div>
        <pre class="log" data-ref="log"></pre>
      </section>
    </div>`;

  const form = root.querySelector<HTMLFormElement>('[data-ref="form"]')!;
  const savedLabel = root.querySelector<HTMLElement>('[data-ref="saved"]')!;

  async function save(patch: Partial<Settings>) {
    const next = { ...store.overview.settings, ...patch };
    try {
      await store.backend.saveSettings(next);
      store.overview.settings = next;
      savedLabel.textContent = "Enregistré";
      applyTheme(next.theme);
    } catch (e) {
      savedLabel.textContent = `Impossible d'enregistrer : ${e}`;
    }
  }

  let nameTimer = 0;
  form.addEventListener("input", (e) => {
    const target = e.target as HTMLInputElement | HTMLSelectElement;
    if (target.name === "name") {
      clearTimeout(nameTimer);
      nameTimer = window.setTimeout(() => save({ name: target.value }), 500);
    }
  });
  form.addEventListener("change", (e) => {
    const target = e.target as HTMLSelectElement;
    if (target.name === "vram") void save({ vram_limit_gib: target.value ? Number(target.value) : null });
    if (target.name === "client_mode") void save({ client_mode: target.value as Settings["client_mode"] });
    if (target.name === "theme") void save({ theme: target.value as Settings["theme"] });
  });
  form.addEventListener("click", (e) => {
    const toggle = (e.target as HTMLElement).closest<HTMLButtonElement>(".toggle");
    if (!toggle) return;
    const value = toggle.getAttribute("aria-checked") !== "true";
    toggle.setAttribute("aria-checked", `${value}`);
    void save({ [toggle.name]: value } as Partial<Settings>);
  });

  const log = root.querySelector<HTMLElement>('[data-ref="log"]')!;
  const count = root.querySelector<HTMLElement>('[data-ref="log-count"]')!;
  let shown = -1;
  function render() {
    if (store.logs.length === shown) return;
    shown = store.logs.length;
    const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
    log.textContent = store.logs.slice(-300).join("\n") || "Rien pour l'instant";
    count.textContent = `${store.logs.length} lignes`;
    if (atBottom) log.scrollTop = log.scrollHeight;
  }
  render();
  const timer = window.setInterval(render, 2000);
  return { update: render, destroy: () => clearInterval(timer) };
}
