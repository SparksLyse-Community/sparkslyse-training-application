// Nombres et durées en français, un seul format partout.

const int = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 0 });
const dec2 = new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const dec1 = new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export const fmtInt = (n: number) => int.format(n);
export const fmtLoss = (n: number | null | undefined) => (n == null || !isFinite(n) ? "—" : dec2.format(n));

export function fmtSigned(n: number): string {
  const s = dec2.format(Math.abs(n));
  return n < 0 ? `−${s}` : `+${s}`;
}

export function fmtTokens(n: number): string {
  if (n >= 1e9) return `${dec1.format(n / 1e9)} milliards de tokens`;
  if (n >= 1e6) return `${int.format(n / 1e6)} millions de tokens`;
  return `${int.format(n)} tokens`;
}

export function fmtBytes(n: number): string {
  if (n >= 1e9) return `${dec1.format(n / 1e9)} Go`;
  if (n >= 1e6) return `${int.format(n / 1e6)} Mo`;
  return `${int.format(n / 1e3)} ko`;
}

export function fmtAgo(seconds: number | null | undefined): string {
  if (seconds == null) return "jamais";
  const d = Math.max(0, Date.now() / 1000 - seconds);
  if (d < 60) return "à l'instant";
  if (d < 3600) return `il y a ${int.format(Math.round(d / 60))} min`;
  if (d < 86400) return `il y a ${int.format(Math.round(d / 3600))} h`;
  return `il y a ${int.format(Math.round(d / 86400))} j`;
}

const dateFmt = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
export const fmtDate = (seconds: number) => dateFmt.format(new Date(seconds * 1000));

export function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}
