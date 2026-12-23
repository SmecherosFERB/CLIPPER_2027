import { useSyncExternalStore } from "react";

/** Preferences of this browser, not of the server: every device has its own. */
export interface Prefs { theme: "auto" | "dark" | "light"; accent: string; motion: "auto" | "off"; cards: "s" | "m" | "l"; sound: boolean; notify: boolean; guides: boolean }
export const ACCENTS: [string, string][] = [["Sunset", "#ff9a4d"], ["Coral", "#ff8a80"], ["Lemon", "#f2d24b"], ["Mint", "#5fd9b8"], ["Sky", "#7bbcff"], ["Lavender", "#bda8ff"]];
const KEY = "clipper.prefs", BASE: Prefs = { theme: "dark", accent: ACCENTS[0][1], motion: "auto", cards: "m", sound: true, notify: false, guides: false };
let now: Prefs = BASE;
try { now = { ...BASE, ...JSON.parse(localStorage.getItem(KEY) ?? "{}") }; } catch { /* base values */ }
const subs = new Set<() => void>(), light = matchMedia("(prefers-color-scheme: light)"), still = matchMedia("(prefers-reduced-motion: reduce)");

function paint() {
  const d = document.documentElement;
  d.dataset.theme = now.theme === "auto" ? (light.matches ? "light" : "dark") : now.theme;
  d.dataset.cards = now.cards;
  d.toggleAttribute("data-still", now.motion === "off" || still.matches);
  d.style.setProperty("--accent", now.accent);
  document.querySelector("meta[name=theme-color]")?.setAttribute("content", d.dataset.theme === "light" ? "#e9f1ef" : "#0e1f22");
}
paint();
light.addEventListener("change", paint);
still.addEventListener("change", paint);
export function setPrefs(v: Partial<Prefs>) {
  now = { ...now, ...v };
  try { localStorage.setItem(KEY, JSON.stringify(now)); } catch { /* no storage left, or private browsing */ }
  paint();
  subs.forEach((f) => f());
}
export const usePrefs = () => useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => now);

let audio: AudioContext | null = null;
/** Two short synthesised notes: no file needed. */
export function chime() {
  try {
    audio ??= new AudioContext();
    void audio.resume();
    const t = audio.currentTime + 0.02;
    [[659.3, 0], [987.8, 0.13]].forEach(([hz, at]) => {
      const o = audio!.createOscillator(), g = audio!.createGain();
      o.type = "sine"; o.frequency.value = hz;
      g.gain.setValueAtTime(0, t + at); g.gain.linearRampToValueAtTime(0.14, t + at + 0.015); g.gain.exponentialRampToValueAtTime(0.0008, t + at + 0.7);
      o.connect(g).connect(audio!.destination); o.start(t + at); o.stop(t + at + 0.75);
    });
  } catch { /* the browser does not allow sound */ }
}
export const canNotify = () => "Notification" in window && window.isSecureContext;
export function announce(title: string, body: string, hash: string) {
  if (now.sound) chime();
  if (now.notify && canNotify() && Notification.permission === "granted" && document.hidden) {
    try { const n = new Notification(title, { body, icon: "/icon.svg" }); n.onclick = () => { window.focus(); location.hash = hash; n.close(); }; } catch { /* some phones require a service worker */ }
  }
}
