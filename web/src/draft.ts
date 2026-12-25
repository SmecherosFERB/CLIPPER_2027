import type { Recipe } from "./types";

/** The recipe on the "New video" page is remembered in this browser. */
export const KEY = "clipper.recipe";

/** File name placeholders from before version 1.2. */
const NAMES: Record<string, string> = { titlu: "title", scor: "score", sursa: "source", data: "date" };
const kind = (v: unknown) => (Array.isArray(v) ? "list" : v === null ? "null" : typeof v);
/** Fills a saved recipe with values added between versions. */
function merge(base: Recipe, saved: any): Recipe {
  const out = structuredClone(base) as any;
  for (const k of Object.keys(out)) {
    if (saved?.[k] === undefined) continue;
    if (kind(out[k]) !== kind(saved[k])) continue;
    out[k] = kind(out[k]) === "object" ? { ...out[k], ...Object.fromEntries(Object.entries(saved[k]).filter(([x, v]) => kind(out[k][x]) === kind(v))) } : saved[k];
  }
  if (out.find.language === "auto") out.find.language = base.find.language; // the default before 1.4.1, not a choice
  out.export.name = out.export.name.replace(/\{(\w+)\}/g, (_: string, k: string) => `{${NAMES[k] ?? k}}`);
  return out;
}

export function lastRecipe(base: Recipe): Recipe {
  try { return merge(base, JSON.parse(localStorage.getItem(KEY) ?? "null")); } catch { return base; }
}
