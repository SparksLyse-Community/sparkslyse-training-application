// L'étoile du logo SparksLyse, reprise de bande-annonce/src/Star.tsx :
// huit branches (deux axes et deux diagonales), tracées en couches de plus en
// plus fines et claires, du bleu nuit au blanc chaud en passant par l'ambre.

export const RAMP = [
  [0, "#002f4a"],
  [0.2, "#00466c"],
  [0.38, "#0669a3"],
  [0.54, "#5ab6fb"],
  [0.64, "#b9c4b4"],
  [0.72, "#ffb55c"],
  [0.82, "#ffd69b"],
  [0.91, "#ffefdb"],
  [1, "#fff9f0"],
];

const hex = (v) => [1, 3, 5].map((i) => parseInt(v.slice(i, i + 2), 16));
const lerp = (a, b, t) => a + (b - a) * t;

export function colorAt(t) {
  let i = 1;
  while (i < RAMP.length - 1 && RAMP[i][0] < t) i++;
  const [t0, c0] = RAMP[i - 1];
  const [t1, c1] = RAMP[i];
  const k = Math.min(1, Math.max(0, (t - t0) / (t1 - t0)));
  const [a, b] = [hex(c0), hex(c1)];
  return `rgb(${a.map((v, j) => Math.round(v + (b[j] - v) * k)).join(" ")})`;
}

export function axes(long, diag) {
  const l = long.toFixed(2);
  const d = (diag * Math.SQRT1_2).toFixed(2);
  return `M0-${l}V${l}M-${l} 0H${l}M-${d}-${d} ${d} ${d}M-${d} ${d} ${d}-${d}`;
}

/** Couches de l'étoile dans un repère de rayon 100. grow = 0 donne un point, 1 l'étoile entière. */
export function starLevels(levels = 26, grow = 1) {
  return Array.from({ length: levels }, (_, i) => {
    const t = i / (levels - 1);
    const half = lerp(26, 4.5, t);
    return {
      d: axes(Math.max(0.01, (lerp(100, 66, t) - half) * grow), Math.max(0.01, (lerp(80, 52, t) - half) * grow)),
      color: colorAt(t),
      width: +(half * 2).toFixed(2),
    };
  });
}
