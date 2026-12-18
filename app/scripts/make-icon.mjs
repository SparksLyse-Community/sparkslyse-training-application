// Génère app-icon.svg : l'étoile SparksLyse sur un carré de nuit.
// Géométrie et rampe reprises de bande-annonce/src/Star.tsx.
//   node scripts/make-icon.mjs && npx tauri icon app-icon.svg
import { writeFileSync } from "node:fs";
import { starLevels } from "../src/star-geometry.mjs";

const size = 1024;
const paths = starLevels(30)
  .map(({ d, color, width }) => `<path d="${d}" stroke="${color}" stroke-width="${width}"/>`)
  .join("");

const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
<defs><linearGradient id="n" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#001a2b"/><stop offset="1" stop-color="#00324f"/></linearGradient></defs>
<rect width="${size}" height="${size}" rx="224" fill="url(#n)"/>
<g transform="translate(512 512) scale(4.1)" fill="none" stroke-linecap="round">${paths}</g>
</svg>`;
writeFileSync(new URL("../app-icon.svg", import.meta.url), svg);
console.log("app-icon.svg écrit");
