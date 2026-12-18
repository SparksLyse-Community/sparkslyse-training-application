// Coque de l'app : barre latérale, navigation et état du worker.

import { connect } from "./backend";
import { icon } from "./icons";
import { mountNetwork } from "./screens/network";
import { mountSaves } from "./screens/saves";
import type { Screen } from "./screens/screen";
import { mountSettings } from "./screens/settings";
import { mountWelcome } from "./screens/welcome";
import { brandMark, glyph } from "./star";
import { createStore, subscribe, workerStatus, type Store } from "./store";
import { applyTheme } from "./theme";

const PAGES = {
  network: { label: "Réseau", icon: "network", mount: mountNetwork },
  saves: { label: "Sauvegardes", icon: "archive", mount: mountSaves },
  settings: { label: "Réglages", icon: "sliders", mount: mountSettings },
} as const;
type Page = keyof typeof PAGES;

const app = document.getElementById("app")!;
let current: Screen | null = null;

function currentPage(): Page {
  const page = location.hash.slice(1) || new URLSearchParams(location.search).get("page") || "network";
  return (page in PAGES ? page : "network") as Page;
}

function mountShell(store: Store) {
  app.innerHTML = `
    <div class="shell">
      <aside class="sidebar">
        <div class="brand">${brandMark()}<span>SparksLyse Training</span></div>
        <nav class="nav" aria-label="Navigation">
          ${Object.entries(PAGES)
            .map(([id, p]) => `<a href="#${id}" data-page="${id}">${icon(p.icon)}<span>${p.label}</span></a>`)
            .join("")}
        </nav>
        <div class="sidebar-status" aria-live="polite">
          <div class="status-line" data-ref="status"></div>
          <div class="status-sub num" data-ref="status-sub"></div>
        </div>
      </aside>
      <main class="main" data-ref="main"></main>
    </div>`;

  const main = app.querySelector<HTMLElement>('[data-ref="main"]')!;
  const statusLine = app.querySelector<HTMLElement>('[data-ref="status"]')!;
  const statusSub = app.querySelector<HTMLElement>('[data-ref="status-sub"]')!;

  function route() {
    const page = currentPage();
    app.querySelectorAll<HTMLAnchorElement>(".nav a").forEach((a) => {
      if (a.dataset.page === page) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    current?.destroy();
    current = PAGES[page].mount(main, store);
    main.scrollTop = 0;
  }

  let lastStatus = "";
  function renderStatus() {
    const s = workerStatus(store);
    const key = `${s.glyph}|${s.text}`;
    if (key !== lastStatus) {
      lastStatus = key;
      statusLine.innerHTML = `${glyph(s.glyph)}<span>${s.text}</span>`;
      document.title = s.glyph === "on" ? "SparksLyse Training · en entraînement" : "SparksLyse Training";
    }
    statusSub.textContent = s.sub;
  }

  window.addEventListener("hashchange", route);
  subscribe(() => {
    renderStatus();
    current?.update();
  });
  route();
  renderStatus();
}

async function boot() {
  const backend = await connect();
  const store = await createStore(backend);
  applyTheme(store.overview.settings.theme);

  if (store.overview.install === "ready") {
    mountShell(store);
  } else {
    current = mountWelcome(app, store, () => {
      current?.destroy();
      current = null;
      location.hash = "#network";
      mountShell(store);
    });
    subscribe(() => current?.update());
  }
}

boot().catch((e) => {
  app.innerHTML = `<div class="page"><h1>L'app n'a pas pu démarrer</h1><pre class="log">${String(e)}</pre></div>`;
});
