// L'étoile SparksLyse en SVG, et le petit glyphe d'état qui sert de signature.

import { colorAt, starLevels } from "./star-geometry.mjs";

/** Étoile complète, centrée en (x, y), de rayon r. `upto` < 1 arrête la rampe avant l'ambre. */
export function starSvg(x: number, y: number, r: number, opts: { levels?: number; upto?: number; className?: string } = {}): string {
  const { levels = 18, upto = 1, className = "" } = opts;
  const layers = starLevels(levels)
    .map((layer: { d: string; width: number }, i: number) => {
      const t = (i / (levels - 1)) * upto;
      return `<path d="${layer.d}" stroke="${colorAt(t)}" stroke-width="${layer.width}"/>`;
    })
    .join("");
  return `<g transform="translate(${x.toFixed(1)} ${y.toFixed(1)}) scale(${(r / 100).toFixed(4)})" fill="none" stroke-linecap="round" class="${className}">${layers}</g>`;
}

/**
 * Glyphe d'état à 8 branches :
 *   on   : en entraînement, toutes les branches pleines
 *   sync : synchronisation, axes pleins et diagonales estompées
 *   off  : hors du réseau ou en pause, tout estompé
 */
export function glyph(state: "on" | "sync" | "off"): string {
  const straight = "M0-8V8M-8 0H8";
  const k = (7 * Math.SQRT1_2).toFixed(2);
  const diagonal = `M-${k}-${k} ${k} ${k}M-${k} ${k} ${k}-${k}`;
  const dim = state === "on" ? 1 : 0.35;
  const axisOpacity = state === "off" ? 0.35 : 1;
  return `<svg class="glyph" data-state="${state}" viewBox="-12 -12 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="3.2">
    <path d="${straight}" opacity="${axisOpacity}"/><path d="${diagonal}" opacity="${dim}"/></svg>`;
}

/** Marque du logo pour la barre latérale : l'étoile en petit. */
export function brandMark(): string {
  return `<svg viewBox="-110 -110 220 220" aria-hidden="true">${starSvg(0, 0, 100, { levels: 12 })}</svg>`;
}
