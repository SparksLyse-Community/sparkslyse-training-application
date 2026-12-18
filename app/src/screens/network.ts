// Écran principal : la constellation, quatre chiffres, la courbe et la dernière sauvegarde.

import { renderLossChart } from "../chart";
import { renderConstellation } from "../constellation";
import { fmtAgo, fmtInt, fmtLoss, fmtSigned, fmtTokens } from "../format";
import { icon } from "../icons";
import { glyph } from "../star";
import { history, refreshOverview, workerStatus, type Store } from "../store";
import type { Screen } from "./screen";

export function mountNetwork(root: HTMLElement, store: Store): Screen {
  root.innerHTML = `
    <div class="page">
      <header class="page-head">
        <div>
          <h1>Réseau</h1>
          <p class="num" data-ref="subtitle"></p>
        </div>
        <div class="actions" data-ref="actions"></div>
      </header>

      <div class="network-grid">
        <section class="sky" data-ref="sky" aria-label="Contributeurs en ligne"></section>
        <section class="stats" aria-label="Chiffres du run">
          <div class="stat"><div class="stat-label">Étape collective</div><div class="stat-value" data-ref="epoch">—</div><div class="stat-sub" data-ref="epoch-sub"></div></div>
          <div class="stat"><div class="stat-label">Loss</div><div class="stat-value" data-ref="loss">—</div><div class="stat-sub" data-ref="loss-sub"></div></div>
          <div class="stat"><div class="stat-label">Contributeurs en ligne</div><div class="stat-value" data-ref="peers">—</div><div class="stat-sub" data-ref="peers-sub"></div></div>
          <div class="stat"><div class="stat-label">Ta contribution</div><div class="stat-value" data-ref="mine">—</div><div class="stat-sub" data-ref="mine-sub"></div></div>
        </section>
      </div>

      <section class="card">
        <div class="epoch-progress">
          <span class="secondary">Époque en cours</span>
          <div class="bar" role="progressbar" aria-label="Séquences de l'époque en cours" data-ref="bar"><span style="transform:scaleX(0)"></span></div>
          <span class="num secondary" data-ref="bar-text"></span>
        </div>
      </section>

      <section class="card">
        <div class="card-head"><h2>Loss du run</h2><span class="muted" data-ref="chart-source"></span></div>
        <div class="chart" data-ref="chart"></div>
        <div class="save-line" data-ref="save"></div>
      </section>
    </div>`;

  const ref = (name: string) => root.querySelector<HTMLElement>(`[data-ref="${name}"]`)!;
  let lastPeersKey = "";
  let lastHistoryLength = -1;
  let lastActions = "";

  function renderActions() {
    const w = store.overview.worker;
    const key = `${w.running}-${w.paused}-${w.wanted}-${w.status}`;
    if (key === lastActions) return;
    lastActions = key;
    const actions = ref("actions");
    if (!w.wanted && !w.running) {
      actions.innerHTML = `<button class="btn primary" data-act="join">Rejoindre l'entraînement</button>`;
    } else {
      actions.innerHTML = `
        ${w.paused
          ? `<button class="btn" data-act="resume">${icon("play")}Reprendre</button>`
          : `<button class="btn" data-act="pause" ${w.running && w.status === "training" ? "" : "disabled"}>${icon("pause")}Mettre en pause</button>`}
        <button class="btn quiet" data-act="leave" ${w.status === "stopping" ? "disabled" : ""}>${icon("logout")}Quitter le réseau</button>`;
    }
  }

  ref("actions").addEventListener("click", async (e) => {
    const act = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-act]")?.dataset.act;
    if (!act) return;
    const b = store.backend;
    try {
      if (act === "join") await b.join();
      if (act === "pause") await b.pause();
      if (act === "resume") await b.resume();
      if (act === "leave") await b.leave();
    } finally {
      await refreshOverview(store);
    }
  });

  function render() {
    const run = store.overview.run;
    const m = store.metrics;
    const g = store.gardien;
    const epoch = m?.global_epoch ?? m?.epoch ?? g?.epoch ?? null;
    const status = workerStatus(store);

    ref("subtitle").textContent = `${run.id} · ${status.text.toLowerCase()}`;
    renderActions();

    // Chiffres
    ref("epoch").textContent = epoch != null ? fmtInt(epoch) : "—";
    ref("epoch-sub").textContent = epoch != null
      ? `sur ${fmtInt(run.total_epochs)} · ${fmtTokens(epoch * run.target_batch_size * run.seq_len)}`
      : "En attente du réseau";

    const points = history(store);
    const loss = m?.loss ?? g?.loss ?? points.at(-1)?.loss ?? null;
    ref("loss").textContent = fmtLoss(loss);
    const hourAgo = Date.now() / 1000 - 3600;
    const past = [...points].reverse().find((p) => p.time <= hourAgo && p.loss != null);
    if (loss != null && past?.loss != null) {
      const delta = loss - past.loss;
      ref("loss-sub").innerHTML = `<span class="${delta <= 0 ? "delta-good" : "delta-bad"}">${fmtSigned(delta)}</span> sur la dernière heure`;
    } else {
      ref("loss-sub").textContent = "Moyenne de l'essaim";
    }

    const peers = store.peers.length ? store.peers : g?.peers ?? [];
    const relayed = peers.filter((p) => p.client_mode).length;
    ref("peers").textContent = fmtInt(peers.length);
    const rate = peers.reduce((s, p) => s + (p.samples_per_second || 0), 0);
    ref("peers-sub").textContent = peers.length
      ? `${fmtInt(rate)} séq./s au total${relayed ? ` · ${relayed} via relais` : ""}`
      : "Aucun pair visible";

    if (m && store.overview.worker.running) {
      ref("mine").textContent = fmtInt(m.samples_total);
      ref("mine-sub").textContent = `séquences depuis le lancement · ${fmtInt(m.samples_per_second)} séq./s`;
    } else {
      ref("mine").textContent = "—";
      ref("mine-sub").textContent = "Rejoins le réseau pour contribuer";
    }

    // Constellation : redessinée seulement quand la liste des pairs change
    const active = store.overview.worker.status === "training";
    const peersKey = `${active}|${peers.map((p) => `${p.peer_id}:${Math.round(p.samples_per_second / 4)}`).join(",")}`;
    if (peersKey !== lastPeersKey) {
      lastPeersKey = peersKey;
      renderConstellation(ref("sky"), { peers, me: store.me, active });
    }

    // Époque en cours
    if (m) {
      const ratio = Math.min(1, m.global_samples / m.target_batch_size);
      ref("bar").querySelector("span")!.style.transform = `scaleX(${ratio})`;
      ref("bar").setAttribute("aria-valuenow", `${Math.round(ratio * 100)}`);
      ref("bar-text").textContent = `${fmtInt(m.global_samples)} / ${fmtInt(m.target_batch_size)} séquences`;
    } else {
      ref("bar-text").textContent = "—";
    }

    // Courbe
    if (points.length !== lastHistoryLength) {
      lastHistoryLength = points.length;
      renderLossChart(ref("chart"), points);
      ref("chart-source").textContent = g?.history?.length ? "Tout le run, d'après le gardien" : "Époques vues depuis ce PC";
    }

    // Dernière sauvegarde
    const saves: { at: number; epoch: number; where: string }[] = [];
    if (store.lastLocalSave) saves.push({ at: store.lastLocalSave.saved_at, epoch: store.lastLocalSave.epoch, where: "sur ce PC" });
    const gs = store.gardienLive ?? g?.gardien;
    if (gs?.last_save) saves.push({ at: gs.last_save, epoch: gs.epoch, where: "par le gardien" });
    saves.sort((a, b) => b.at - a.at);
    const hub = g?.gardien.last_push ?? store.gardienLive?.last_push;
    ref("save").innerHTML = saves.length
      ? `${glyph(status.glyph)}<span>Sauvegardé ${fmtAgo(saves[0].at)} · étape ${fmtInt(saves[0].epoch)} · ${saves[0].where}${hub ? ` · Hugging Face ${fmtAgo(hub)}` : ""}</span>`
      : `${glyph("off")}<span>Pas encore de sauvegarde</span>`;
  }

  const onResize = () => {
    lastHistoryLength = -1;
    render();
  };
  window.addEventListener("resize", onResize);
  render();
  return { update: render, destroy: () => window.removeEventListener("resize", onResize) };
}
