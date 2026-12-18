// La constellation des contributeurs, reprise de la planche « Équipe : sept étoiles ».
// Une étoile par pair, ta propre étoile au centre avec l'ambre de la rampe complète,
// les autres en bleu (rampe arrêtée avant l'ambre). La taille suit le débit.
// Les liens bleus relient les pairs qui moyennent ensemble.

import { escapeHtml, fmtInt, fmtLoss } from "./format";
import { starSvg } from "./star";
import type { Peer } from "./types";

const W = 1000;
const H = 560;
const CX = W / 2;
const CY = H / 2 - 12;

function hash(s: string): number {
  let h = 2166136261;
  for (const c of s) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return (h >>> 0) / 4294967296;
}

interface Placed {
  peer: Peer;
  x: number;
  y: number;
  r: number;
  mine: boolean;
}

/** Positions stables : l'angle vient de l'identifiant du pair, l'anneau de son rang. */
function place(peers: Peer[], me: string): Placed[] {
  const others = peers.filter((p) => p.peer_id !== me).sort((a, b) => b.samples_per_second - a.samples_per_second);
  const mine = peers.find((p) => p.peer_id === me);
  const maxRate = Math.max(1, ...peers.map((p) => p.samples_per_second));
  const size = (p: Peer) => 14 + 22 * Math.sqrt(p.samples_per_second / maxRate);

  const placed: Placed[] = [];
  if (mine) placed.push({ peer: mine, x: CX, y: CY, r: 46, mine: true });

  const rings = [
    { count: 6, rx: 230, ry: 150 },
    { count: 12, rx: 400, ry: 220 },
    { count: 40, rx: 470, ry: 250 },
  ];
  let index = 0;
  for (const ring of rings) {
    const slice = others.slice(index, index + ring.count);
    if (!slice.length) break;
    const offset = hash(slice.map((p) => p.peer_id).join()) * Math.PI * 2;
    slice.forEach((peer, i) => {
      const jitter = (hash(peer.peer_id) - 0.5) * 0.5;
      const angle = offset + (i / slice.length) * Math.PI * 2 + jitter;
      placed.push({ peer, x: CX + Math.cos(angle) * ring.rx, y: CY + Math.sin(angle) * ring.ry, r: size(peer), mine: false });
    });
    index += ring.count;
  }
  return placed;
}

/** Générateur pseudo-aléatoire à graine fixe : la poussière ne bouge pas d'un rendu à l'autre. */
function mulberry32(seed: number) {
  return () => {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function dust(): string {
  const rand = mulberry32(1797);
  let out = "";
  for (let i = 0; i < 46; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = 1.2 + rand() * 4.6;
    const o = (0.25 + rand() * 0.45).toFixed(2);
    out += i % 3 === 0
      ? `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${(r * 0.6).toFixed(1)}" fill="#fff" opacity="${o}"/>`
      : `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r.toFixed(1)}" fill="none" stroke="#fff" stroke-width="1.2" opacity="${o}"/>`;
  }
  return out;
}

const DUST = dust();

export interface ConstellationState {
  peers: Peer[];
  me: string | null;
  active: boolean; // ton worker entraîne
}

export function renderConstellation(host: HTMLElement, state: ConstellationState) {
  const placed = place(state.peers, state.me ?? "");
  const center = placed.find((p) => p.mine);
  const others = placed.filter((p) => !p.mine);

  let links = "";
  if (center) {
    for (const p of others.slice(0, 18)) {
      links += `<line x1="${center.x}" y1="${center.y}" x2="${p.x.toFixed(1)}" y2="${p.y.toFixed(1)}"/>`;
    }
  }
  // Anneau intérieur relié de proche en proche, comme sur la planche
  const inner = others.slice(0, 6);
  inner.forEach((p, i) => {
    const q = inner[(i + 1) % inner.length];
    if (inner.length > 2) links += `<line x1="${p.x.toFixed(1)}" y1="${p.y.toFixed(1)}" x2="${q.x.toFixed(1)}" y2="${q.y.toFixed(1)}"/>`;
  });

  const stars = placed
    .map((p, i) => {
      const star = starSvg(p.x, p.y, p.r, { levels: p.mine ? 22 : 12, upto: p.mine ? 1 : 0.58 });
      const label = p.mine || i < 7 ? labelFor(p) : "";
      return `<g class="peer${p.mine && !state.active ? " dim" : ""}" data-id="${escapeHtml(p.peer.peer_id)}" style="--i:${i % 7}">
        <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${Math.max(24, p.r)}" fill="transparent"/>
        <g class="breathe" style="transform-origin:${p.x.toFixed(1)}px ${p.y.toFixed(1)}px">${star}</g>${label}</g>`;
    })
    .join("");

  host.innerHTML = `
    <svg class="constellation" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid slice" role="img" aria-label="${state.peers.length} contributeurs en ligne">
      <style>
        .breathe { animation: breathe 7s ease-in-out infinite; animation-delay: calc(var(--i) * -1.1s); }
        .dim { opacity: .45 }
        .peer-label { fill: #cfe0ec; font: 400 13px var(--font); text-anchor: middle; }
        .peer-label.me { fill: #ffe0b8; font-weight: 500; }
        @keyframes breathe { 50% { transform: scale(1.05); } }
        @media (prefers-reduced-motion: reduce) { .breathe { animation: none } }
      </style>
      <g>${DUST}</g>
      <g stroke="#5ab6fb" stroke-width="1.5" opacity="${state.active ? 0.5 : 0.25}" ${state.active ? "" : 'stroke-dasharray="4 6"'}>${links}</g>
      ${stars}
    </svg>
    <div class="sky-tip" role="tooltip"></div>`;

  if (!placed.length) {
    host.insertAdjacentHTML("beforeend", `<div class="sky-empty">Personne en ligne pour l'instant</div>`);
  }

  const tip = host.querySelector<HTMLElement>(".sky-tip")!;
  const svg = host.querySelector("svg")!;
  host.querySelectorAll<SVGGElement>(".peer").forEach((node) => {
    const p = placed.find((q) => q.peer.peer_id === node.dataset.id);
    if (!p) return;
    node.addEventListener("pointerenter", () => {
      const box = svg.getBoundingClientRect();
      const scale = Math.max(box.width / W, box.height / H);
      const offsetX = (box.width - W * scale) / 2;
      const offsetY = (box.height - H * scale) / 2;
      tip.style.left = `${offsetX + p.x * scale}px`;
      tip.style.top = `${offsetY + (p.y - p.r) * scale}px`;
      const who = p.mine ? "Toi" : p.peer.name ? escapeHtml(p.peer.name) : "Anonyme";
      tip.innerHTML = `<b>${who}</b> · ${fmtInt(p.peer.samples_per_second)} séq./s<br>${fmtInt(p.peer.samples_total)} séquences · loss ${fmtLoss(p.peer.loss)}${p.peer.client_mode ? "<br>via un relais" : ""}`;
      tip.classList.add("visible");
    });
    node.addEventListener("pointerleave", () => tip.classList.remove("visible"));
  });
}

function labelFor(p: Placed): string {
  const text = p.mine ? "Toi" : p.peer.name || "";
  if (!text) return "";
  return `<text class="peer-label${p.mine ? " me" : ""}" x="${p.x.toFixed(1)}" y="${(p.y + p.r + 18).toFixed(1)}">${escapeHtml(text.slice(0, 20))}</text>`;
}
