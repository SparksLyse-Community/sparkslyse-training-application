// Premier lancement : « Rejoindre » (vérification du matériel) puis « Installation ».
// À droite, le lever d'étoile de la planche d'accueil SparksLyse.

import { escapeHtml } from "../format";
import { icon } from "../icons";
import { brandMark, glyph, starSvg } from "../star";
import { changed, refreshOverview, type Store } from "../store";
import type { InstallProgress } from "../types";
import type { Screen } from "./screen";

const HALO = "M0-74V74M-74 0H74M-38.2-38.2 38.2 38.2M-38.2 38.2 38.2-38.2";

function horizon(): string {
  const halos = [10.8, 8.6, 6.8]
    .map((s) => `<g transform="translate(400 960) scale(${s * 0.5})"><path d="${HALO}" fill="none" stroke="#5ab6fb" stroke-linecap="round" stroke-width="52" opacity="0.08"/></g>`)
    .join("");
  return `<svg viewBox="0 0 800 900" preserveAspectRatio="xMidYMax slice" role="img" aria-label="L'étoile SparksLyse qui se lève sur l'horizon">
    <g class="rise">${halos}${starSvg(400, 960, 360, { levels: 40 })}</g>
  </svg>`;
}

export function mountWelcome(root: HTMLElement, store: Store, onReady: () => void): Screen {
  let mode: "join" | "install" = store.overview.install === "outdated" ? "install" : "join";
  let installing = false;

  root.innerHTML = `
    <div class="welcome">
      <section class="welcome-text">
        <div class="brand">${brandMark()}<span>SparksLyse Training</span></div>
        <div data-ref="body"></div>
      </section>
      <section class="horizon" aria-hidden="false">${horizon()}</section>
    </div>`;
  const body = root.querySelector<HTMLElement>('[data-ref="body"]')!;

  function renderJoin() {
    const hw = store.hardware;
    const checks = hw?.checks ?? [
      { id: "gpu", label: "Carte graphique", ok: false, detail: "Vérification…" },
      { id: "disk", label: "Espace disque", ok: false, detail: "Vérification…" },
    ];
    body.innerHTML = `
      <h1>Prête ta carte graphique à SparksLyse</h1>
      <p class="lead">Ton PC rejoint l'entraînement collectif d'un modèle de langue français, ouvert et entraîné depuis zéro. Si tu te déconnectes, les autres continuent et ton travail reste dans le modèle.</p>
      <ul class="checks" aria-live="polite">
        ${checks
          .map((c) => {
            const state = !hw ? "pending" : c.ok ? "ok" : c.id === "wsl" ? "pending" : "ko";
            const ic = state === "ok" ? "check" : state === "ko" ? "alert" : "circle";
            return `<li class="${state}">${icon(ic)}<span>${escapeHtml(c.label)}</span><span class="detail">${escapeHtml(c.detail)}</span></li>`;
          })
          .join("")}
      </ul>
      <div class="welcome-actions">
        <button class="btn primary large" data-act="install" ${hw ? "" : "disabled"}>Rejoindre l'entraînement</button>
        ${hw && !hw.ready ? `<span class="muted">Tu peux essayer quand même, l'entraînement sera lent</span>` : ""}
      </div>`;
  }

  function renderInstall() {
    const p = store.install;
    const steps = p?.steps ?? (store.overview.platform === "windows"
      ? ["WSL 2", "Distribution SparksLyse", "Python 3.11", "PyTorch et worker"]
      : ["Python 3.11", "PyTorch et worker"]);
    const index = p?.index ?? 0;
    const failed = p?.state === "error" || p?.state === "reboot";
    body.innerHTML = `
      <h1>Installation</h1>
      <p class="lead">Une seule fois. Environ 4 Go à télécharger, puis l'app rejoint le réseau toute seule.</p>
      <ol class="steps">
        ${steps
          .map((label, i) => {
            const state = p?.state === "done" || i < index ? "done" : i === index && !failed ? "running" : "waiting";
            return `<li data-state="${state}">${glyph(state === "done" ? "on" : state === "running" ? "sync" : "off")}<span>${escapeHtml(label)}</span></li>`;
          })
          .join("")}
      </ol>
      <div class="install-detail num">${escapeHtml(failed ? "" : p?.detail ?? "Préparation")}</div>
      ${failed ? `<div class="error-box">${escapeHtml(p!.detail)}</div>` : ""}
      ${p?.state === "error" ? `<div class="welcome-actions"><button class="btn" data-act="install">${icon("retry")}Réessayer</button></div>` : ""}`;
  }

  async function install() {
    if (installing) return;
    installing = true;
    mode = "install";
    store.install = null;
    render();
    try {
      await store.backend.install();
      await refreshOverview(store);
      // store.install a changé pendant l'attente, par l'événement « install »
      const progress = store.install as InstallProgress | null;
      if (store.overview.install === "ready" || progress?.state === "done") {
        await store.backend.join();
        await refreshOverview(store);
        onReady();
      }
    } catch {
      // l'erreur arrive aussi par l'événement « install » et s'affiche
    } finally {
      installing = false;
      changed();
    }
  }

  body.addEventListener("click", (e) => {
    if ((e.target as HTMLElement).closest('[data-act="install"]')) void install();
  });

  function render() {
    if (mode === "join") renderJoin();
    else renderInstall();
  }

  if (!store.hardware) {
    void store.backend.checkHardware().then((hw) => {
      store.hardware = hw;
      changed();
    });
  }
  if (mode === "install") void install();
  render();
  return { update: render, destroy() {} };
}
