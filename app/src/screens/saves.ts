// Sauvegardes : où se trouve l'état du modèle, et d'où l'app repartirait.

import { escapeHtml, fmtAgo, fmtBytes, fmtDate, fmtInt, fmtLoss } from "../format";
import { icon } from "../icons";
import { refreshCheckpoints, refreshGardien, type Store } from "../store";
import type { Screen } from "./screen";

export function mountSaves(root: HTMLElement, store: Store): Screen {
  root.innerHTML = `
    <div class="page">
      <header class="page-head">
        <div>
          <h1>Sauvegardes</h1>
          <p>L'état du modèle existe à trois endroits. Au démarrage, l'app repart du plus récent</p>
        </div>
      </header>
      <section class="card">
        <table class="table">
          <thead><tr><th>Où</th><th>Étape</th><th>Date</th><th class="right">Loss</th><th class="right">Taille</th></tr></thead>
          <tbody data-ref="rows"></tbody>
        </table>
      </section>
      <section class="card prose">
        <div class="card-head"><h2>Si une machine se déconnecte</h2></div>
        <p>Les autres contributeurs continuent sans elle. L'époque se remplit un peu plus lentement, et on perd au plus les gradients qu'elle n'avait pas encore partagés.</p>
        <p>Quand elle revient, l'app télécharge l'état du réseau avant de reprendre. Si tout le monde est parti, le gardien garde le dernier état et le premier contributeur de retour repart de là.</p>
        <p>Ce PC garde ses deux derniers checkpoints. Le gardien en garde cinq et pousse le modèle sur Hugging Face toutes les heures.</p>
      </section>
    </div>`;

  const rows = root.querySelector<HTMLElement>('[data-ref="rows"]')!;

  function render() {
    const lines: string[] = [];
    for (const c of store.localCheckpoints) {
      lines.push(row("drive", "Ce PC", c.epoch, c.saved_at, c.loss, c.size_bytes));
    }
    const g = store.gardien;
    for (const c of g?.checkpoints ?? []) {
      lines.push(row("server", "Gardien", c.epoch, c.saved_at, c.loss, c.size_bytes));
    }
    if (g?.gardien.last_push && g.gardien.hub_repo) {
      lines.push(row("cloud", `Hugging Face · ${escapeHtml(g.gardien.hub_repo)}`, null, g.gardien.last_push, null, null));
    }
    rows.innerHTML = lines.length
      ? lines.join("")
      : `<tr><td colspan="5" class="muted">Aucune sauvegarde pour l'instant. Le premier checkpoint arrive après dix époques d'entraînement</td></tr>`;
  }

  void refreshCheckpoints(store);
  void refreshGardien(store);
  render();
  return { update: render, destroy() {} };
}

function row(iconName: string, where: string, epoch: number | null, at: number, loss: number | null, size: number | null): string {
  return `<tr>
    <td><span class="where">${icon(iconName)}${where}</span></td>
    <td>${epoch != null ? fmtInt(epoch) : "Dernière version"}</td>
    <td><span title="${fmtDate(at)}">${fmtAgo(at)}</span></td>
    <td class="right">${fmtLoss(loss)}</td>
    <td class="right">${size != null ? fmtBytes(size) : "—"}</td>
  </tr>`;
}
