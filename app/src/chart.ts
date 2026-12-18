// Courbe de loss du run : une seule ligne d'accent sur une grille discrète.

import { fmtInt, fmtLoss } from "./format";
import type { HistoryPoint } from "./types";

const PAD = { top: 12, right: 12, bottom: 28, left: 44 };

function niceTicks(min: number, max: number, count: number): number[] {
  const span = max - min || 1;
  const step0 = span / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) ?? step0;
  const ticks = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) ticks.push(+v.toFixed(6));
  return ticks;
}

/** Graduations lisibles sur une échelle logarithmique : 1, 1,5, 2, 3, 4, 6, 8, 10… */
function logTicks(min: number, max: number): number[] {
  const steps = [1, 1.5, 2, 3, 4, 6, 8];
  const all: number[] = [];
  for (let mag = 10 ** Math.floor(Math.log10(min)); mag <= max * 10; mag *= 10) {
    for (const s of steps) if (s * mag >= min && s * mag <= max) all.push(+(s * mag).toPrecision(3));
  }
  // Pas plus de 5 graduations : on en saute une sur deux si besoin
  return all.length > 5 ? all.filter((_, i) => i % Math.ceil(all.length / 5) === 0) : all;
}

/** Garde au plus `max` points en moyennant par paquets, pour une ligne lisible. */
function downsample(points: HistoryPoint[], max: number): HistoryPoint[] {
  if (points.length <= max) return points;
  const size = points.length / max;
  const out: HistoryPoint[] = [];
  for (let i = 0; i < max; i++) {
    const chunk = points.slice(Math.floor(i * size), Math.floor((i + 1) * size));
    const losses = chunk.map((p) => p.loss!).filter((l) => l != null);
    out.push({ ...chunk[chunk.length - 1], loss: losses.reduce((a, b) => a + b, 0) / losses.length });
  }
  return out;
}

export function renderLossChart(host: HTMLElement, history: HistoryPoint[]) {
  const raw = history.filter((p) => p.loss != null && isFinite(p.loss));
  if (raw.length < 2) {
    host.innerHTML = `<div class="chart-empty">La courbe apparaît après quelques époques</div>`;
    return;
  }
  const points = downsample(raw, 240);
  const width = host.clientWidth || 800;
  const height = host.clientHeight || 300;
  const iw = width - PAD.left - PAD.right;
  const ih = height - PAD.top - PAD.bottom;

  const xs = points.map((p) => p.epoch);
  const ys = points.map((p) => p.loss!);
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
  // Échelle logarithmique : la chute des premières époques n'écrase pas le reste du run
  const yMin = Math.max(0.05, Math.min(...ys) * 0.94);
  const yMax = Math.max(...ys) * 1.04;
  const [l0, l1] = [Math.log(yMin), Math.log(yMax)];
  const sx = (x: number) => PAD.left + ((x - x0) / (x1 - x0 || 1)) * iw;
  const sy = (y: number) => PAD.top + (1 - (Math.log(Math.max(y, yMin)) - l0) / (l1 - l0 || 1)) * ih;

  const line = points.map((p, i) => `${i ? "L" : "M"}${sx(p.epoch).toFixed(1)} ${sy(p.loss!).toFixed(1)}`).join("");
  const area = `${line}L${sx(x1).toFixed(1)} ${PAD.top + ih}L${sx(x0).toFixed(1)} ${PAD.top + ih}Z`;
  const yTicks = logTicks(yMin, yMax);
  const xTicks = niceTicks(x0, x1, 6);

  host.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Loss par étape, échelle logarithmique, de ${fmtLoss(ys[0])} à ${fmtLoss(ys[ys.length - 1])}">
      <g class="grid">${yTicks.map((t) => `<line x1="${PAD.left}" x2="${width - PAD.right}" y1="${sy(t).toFixed(1)}" y2="${sy(t).toFixed(1)}"/>`).join("")}</g>
      <g class="axis">
        ${yTicks.map((t) => `<text x="${PAD.left - 10}" y="${(sy(t) + 4).toFixed(1)}" text-anchor="end">${t.toLocaleString("fr-FR")}</text>`).join("")}
        ${xTicks.map((t) => `<text x="${sx(t).toFixed(1)}" y="${height - 8}" text-anchor="middle">${fmtInt(t)}</text>`).join("")}
      </g>
      <path class="area" d="${area}"/>
      <path class="series" d="${line}"/>
      <g class="cursor" style="display:none"><line y1="${PAD.top}" y2="${PAD.top + ih}"/><circle r="4"/></g>
    </svg>
    <div class="chart-tip" style="display:none"></div>`;

  const svg = host.querySelector("svg")!;
  const cursor = host.querySelector<SVGGElement>(".cursor")!;
  const tip = host.querySelector<HTMLElement>(".chart-tip")!;
  svg.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * width;
    const epoch = x0 + ((x - PAD.left) / iw) * (x1 - x0);
    let best = points[0];
    for (const p of points) if (Math.abs(p.epoch - epoch) < Math.abs(best.epoch - epoch)) best = p;
    const px = sx(best.epoch);
    const py = sy(best.loss!);
    cursor.style.display = "";
    cursor.querySelector("line")!.setAttribute("x1", `${px}`);
    cursor.querySelector("line")!.setAttribute("x2", `${px}`);
    cursor.querySelector("circle")!.setAttribute("cx", `${px}`);
    cursor.querySelector("circle")!.setAttribute("cy", `${py}`);
    tip.style.display = "";
    tip.style.left = `${(px / width) * 100}%`;
    tip.textContent = `Étape ${fmtInt(best.epoch)} · loss ${fmtLoss(best.loss)}`;
  });
  svg.addEventListener("pointerleave", () => {
    cursor.style.display = "none";
    tip.style.display = "none";
  });
}
