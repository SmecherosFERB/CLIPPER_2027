import { Component, createContext, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { Boot, Font, Signal, Summary } from "./types";

export interface Store {
  boot: Boot; setBoot: (f: (b: Boot) => Boot) => void; projects: Summary[]; toast: (m: string, bad?: boolean) => void;
  /** goes up on every reconnect: whatever is on screen must be read again */
  epoch: number;
  /** changes on every event of that project */
  live: Record<string, { summary?: Summary; renders?: Record<string, import("./types").RenderState & { dirty: boolean; rev: number }>; n: number }>;
}
export const Ctx = createContext<Store>(null!);
export const useStore = () => useContext(Ctx);

/** A mistake in one part of the page no longer leaves a blank screen. */
export class Guard extends Component<{ children: ReactNode }, { e: Error | null }> {
  state = { e: null as Error | null };
  static getDerivedStateFromError(e: Error) { return { e }; }
  render() {
    if (!this.state.e) return this.props.children;
    return (
      <div className="solo"><h1>This page stopped working</h1><p>Your videos and clips are safe. Reload the page; if it happens again, send the report from Settings, Diagnostics.</p>
        <p className="dim">{String(this.state.e.message ?? this.state.e).slice(0, 200)}</p>
        <div className="actions"><button type="button" className="btn primary" onClick={() => location.reload()}>Reload</button><a className="btn" href="#/settings/diagnostics" onClick={() => this.setState({ e: null })}>Diagnostics</a></div></div>
    );
  }
}

export const SIGNALS: { id: Signal; name: string; tip: string }[] = [
  { id: "hook", name: "Hook", tip: "How fast the first seconds grab attention: questions, numbers, strong claims." },
  { id: "flow", name: "Coherence", tip: "Starts and ends cleanly, and makes sense without the rest of the video." },
  { id: "value", name: "Value", tip: "Dense information, advice, emotion." },
  { id: "energy", name: "Energy", tip: "Laughter, applause, raised voices, movement on screen." },
  { id: "audience", name: "Audience", tip: "What viewers replayed most on YouTube, clipped on Twitch or laughed at in the chat. Only for links that have it." },
];

/** Makes a font usable in the page. */
export function loadFont(f: Font) {
  const face = new FontFace(f.name, `url(${f.mine ? "/api/fonts" : "/fonts"}/${f.file})`);
  document.fonts.add(face);
  face.load().catch(() => {});
}

type P = { [k: string]: ReactNode };
const D: P = {
  send: <path d="M12 15V4M8 8l4-4 4 4M7 11H5v9h14v-9h-2" />,
  follow: <><path d="M4 11a9 9 0 0 1 9 9M4 4a16 16 0 0 1 16 16" /><circle cx="5.500" cy="18.500" r="1.500" fill="currentColor" /></>,
  plus: <path d="M12 5v14M5 12h14" />, gear: <><circle cx="12" cy="12" r="3.2" /><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.2 2.2M16.2 16.2l2.2 2.2M18.4 5.6l-2.2 2.2M7.8 16.2l-2.2 2.2" /></>,
  play: <path d="M8 5l11 7-11 7z" fill="currentColor" />, pause: <path d="M8 5v14M16 5v14" strokeWidth="3" />, down: <path d="M12 4v11M7 11l5 5 5-5M5 20h14" />,
  edit: <path d="M4 20l1-4L16 5l3 3L8 19zM14 7l3 3" />, trash: <path d="M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13" />, copy: <><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M15 5H6a2 2 0 0 0-2 2v9" /></>,
  smile: <><circle cx="12" cy="12" r="8.500" /><path d="M8.500 14a4 4 0 0 0 7 0M9 9.500v.5M15 9.500v.5" /></>, swap: <path d="M4 5h7v14H4zM15 5l5 7-5 7zM11 12h4" />, flag: <path d="M6 21V4M6 5h12l-3 4 3 4H6" />, image: <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M4 17l5-5 4 4 3-3 4 4" /><circle cx="15.500" cy="9.500" r="1.200" /></>,
  close: <path d="M6 6l12 12M18 6L6 18" />, back: <path d="M15 5l-7 7 7 7" />, search: <><circle cx="11" cy="11" r="6" /><path d="M16 16l4 4" /></>,
  cut: <><circle cx="6" cy="7" r="2.5" /><circle cx="6" cy="17" r="2.5" /><path d="M8 8.5L20 17M8 15.5L20 7" /></>, menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  brush: <path d="M4 20c3 0 5-1 5-4a2.5 2.5 0 0 1 4-1M12 14l8-9-9 8" />, stop: <rect x="6" y="6" width="12" height="12" rx="1" />, undo: <path d="M4 12a8 8 0 1 0 2.5-5.8M4 3v5h5" />, redo: <path d="M20 12a8 8 0 1 1-2.5-5.8M20 3v5h-5" />,
  up: <path d="M12 20V8M7 12l5-5 5 5M5 4h14" />, count: <><rect x="4" y="5" width="7" height="14" rx="1.5" /><path d="M15 5h5M15 12h5M15 19h5" /></>,
  target: <><circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="3.2" /><path d="M12 2v4M12 18v4M2 12h4M18 12h4" /></>, frame: <><rect x="7" y="3" width="10" height="18" rx="2" /><path d="M3 8v8M21 8v8" /></>,
  drop: <path d="M12 3c4 5 6 8 6 11a6 6 0 0 1-12 0c0-3 2-6 6-11zM12 17a3 3 0 0 0 3-3" />, text: <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M7 15h4M14 15h3M7 11h2M12 11h5" /></>,
  title: <path d="M5 7V5h14v2M12 5v14M9 19h6" />, sound: <path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 10.5v3" />, badge: <path d="M12 3l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 16.4 6.8 19.200l1-5.900L3.500 9.200l5.900-.800z" />,
  box: <path d="M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8" />, spark: <path d="M12 3l1.800 5.200L19 10l-5.200 1.800L12 17l-1.800-5.200L5 10l5.200-1.800zM19 16v4M17 18h4" />, tube: <><rect x="3" y="6" width="18" height="12" rx="3.500" /><path d="M10.500 9.500l4 2.500-4 2.500z" /></>,
  book: <path d="M5 5a2 2 0 0 1 2-2h12v15H7a2 2 0 0 0-2 2zM5 20a2 2 0 0 0 2 1h12M9 7h6M9 11h4" />, chip: <><rect x="7" y="7" width="10" height="10" rx="1.500" /><path d="M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4" /></>,
  pulse: <path d="M3 12h4l3-7 4 14 3-7h4" />, disk: <><ellipse cx="12" cy="6" rx="7" ry="3" /><path d="M5 6v12c0 1.700 3.100 3 7 3s7-1.300 7-3V6M5 12c0 1.700 3.100 3 7 3s7-1.300 7-3" /></>, grid: <><rect x="4" y="4" width="7" height="7" rx="1.500" /><rect x="13" y="4" width="7" height="7" rx="1.500" /><rect x="4" y="13" width="7" height="7" rx="1.500" /><rect x="13" y="13" width="7" height="7" rx="1.500" /></>, phone: <><rect x="7" y="2.500" width="10" height="19" rx="2.500" /><path d="M11 18.500h2" /></>, info: <><circle cx="12" cy="12" r="8.500" /><path d="M12 11v5M12 7.800v.2" /></>, keys: <><rect x="3" y="6" width="18" height="12" rx="2" /><path d="M7 10h.01M11 10h.01M15 10h.01M8 14h8" /></>, mic: <><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></>, check: <path d="M5 13l4 4L19 7" />,
};
export const Icon = ({ n }: { n: keyof typeof D & string }) => (
  <svg className="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>{D[n]}</svg>
);

export function Seg<T extends string | number>({ label, value, options, onChange, hideLabel }: {
  label: string; value: T; options: { v: T; t: string; tip?: string }[]; onChange: (v: T) => void; hideLabel?: boolean;
}) {
  return (
    <div className="field" role="radiogroup" aria-label={label}>
      {!hideLabel && <span className="label">{label}</span>}
      <div className="seg">
        {options.map((o) => (
          <button type="button" key={o.v} role="radio" aria-checked={o.v === value} title={o.tip} onClick={() => onChange(o.v)}>{o.t}</button>
        ))}
      </div>
    </div>
  );
}

export function Slider({ label, value, min, max, step = 1, onChange, show, color, zero }: {
  label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void; show?: (v: number) => string; color?: string; zero?: number; // the neutral point, for values that go both ways
}) {
  const id = useId();
  const at = (v: number) => ((v - min) / (max - min)) * 100, from = zero === undefined ? 0 : at(zero), to = at(value);
  return (
    <div className="field slider">
      <label className="label" htmlFor={id}>{label}</label>
      <output htmlFor={id}>{show ? show(value) : value}</output>
      <input id={id} type="range" min={min} max={max} step={step} value={value} style={{ "--a": `${Math.min(from, to)}%`, "--p": `${Math.max(from, to)}%`, "--c": color } as React.CSSProperties}
        aria-valuetext={show?.(value)} onChange={(e) => onChange(Number(e.target.value))} onDoubleClick={zero === undefined ? undefined : () => onChange(zero)} />
    </div>
  );
}

export function Toggle({ label, hint, value, onChange }: { label: string; hint?: string; value: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="toggle">
      <input type="checkbox" role="switch" checked={value} onChange={(e) => onChange(e.target.checked)} />
      <span className="track" aria-hidden />
      <span><b>{label}</b>{hint && <small>{hint}</small>}</span>
    </label>
  );
}

export function ColorField({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="color"><input type="color" value={value} onChange={(e) => onChange(e.target.value)} /><span>{label}</span></label>
  );
}

export function Text({ label, value, onChange, placeholder, type = "text", hint, multi }: {
  label: string; value: string; onChange: (v: string) => void; placeholder?: string; type?: string; hint?: string; multi?: number;
}) {
  const id = useId();
  return (
    <div className="field">
      <label className="label" htmlFor={id}>{label}</label>
      {multi ? <textarea id={id} rows={multi} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
        : <input id={id} type={type} value={value} placeholder={placeholder} autoComplete="off" onChange={(e) => onChange(e.target.value)} />}
      {hint && <small className="hint">{hint}</small>}
    </div>
  );
}

export function Pick({ label, value, options, onChange, hint }: {
  label: string; value: string; options: { v: string; t: string; font?: string }[]; onChange: (v: string) => void; hint?: string;
}) {
  const id = useId();
  return (
    <div className="field">
      <label className="label" htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} style={{ fontFamily: options.find((o) => o.v === value)?.font }}>
        {options.map((o) => <option key={o.v} value={o.v} style={{ fontFamily: o.font }}>{o.t}</option>)}
      </select>
      {hint && <small className="hint">{hint}</small>}
    </div>
  );
}

/** Sections beside the content; in narrow spaces they become a scrolling row. */
export interface NavItem<T extends string> { id: T; name: string; icon: string; note?: string; changed?: boolean }
export function Sections<T extends string>({ items, at, go, label, children }: { items: NavItem<T>[]; at: T; go: (id: T) => void; label: string; children: ReactNode }) {
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => { // keep the selected section visible in the scrolling row without moving the page
    const el = list.current?.querySelector<HTMLElement>("[aria-selected=true]");
    if (el && list.current!.scrollWidth > list.current!.clientWidth) list.current!.scrollTo({ left: el.offsetLeft - 24, behavior: "smooth" });
  }, [at]);
  const key = (e: React.KeyboardEvent) => {
    const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (!d) return;
    e.preventDefault();
    const k = (items.findIndex((x) => x.id === at) + d + items.length) % items.length;
    go(items[k].id);
    (list.current!.children[k] as HTMLElement).focus();
  };
  return (
    <div className="sections" data-at={at}><div className="sec-grid">
      <div className="rail" role="tablist" aria-label={label} ref={list} onKeyDown={key}>
        {items.map((x) => (
          <button type="button" key={x.id} role="tab" aria-selected={at === x.id} tabIndex={at === x.id ? 0 : -1} onClick={() => go(x.id)}>
            <Icon n={x.icon} /><span><b>{x.name}</b>{x.note && <small>{x.note}</small>}</span>{x.changed && <i className="dot" title="Differs from the default values" />}
          </button>
        ))}
      </div>
      <div className="panel" role="tabpanel" key={at}>{children}</div>
    </div></div>
  );
}

/** A group of related settings. */
export const Group = ({ title, hint, children }: { title?: string; hint?: string; children: ReactNode }) => (
  <section className="group">{title && <h3>{title}</h3>}{hint && <p className="hint">{hint}</p>}{children}</section>
);

/** Button that needs a second press for actions that cannot be undone. */
export function Danger({ children, confirm, onConfirm, className = "btn quiet", label }: { children: ReactNode; confirm: string; onConfirm: () => void; className?: string; label?: string }) { // label: for a button with only an icon
  const [ask, setAsk] = useState(false);
  useEffect(() => {
    if (!ask) return;
    const t = setTimeout(() => setAsk(false), 3500);
    return () => clearTimeout(t);
  }, [ask]);
  return (
    <button type="button" className={`${className} ${ask ? "danger" : ""}`} title={label} aria-label={ask ? undefined : label} onClick={() => (ask ? (setAsk(false), onConfirm()) : setAsk(true))}>
      {ask ? confirm : children}
    </button>
  );
}

/** Copies text. Browsers offer the clipboard only over https or on localhost; at a server address on the local network the old way still works. */
export async function copyText(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* the old way */ }
  const back = document.activeElement as HTMLElement | null, box = document.createElement("textarea");
  box.value = text;
  box.style.cssText = "position:fixed;top:0;left:0;opacity:0;font-size:16px"; // 16px: phones do not zoom in
  (document.querySelector("dialog[open]") ?? document.body).append(box); // outside an open dialog nothing can be selected
  box.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { /* not allowed */ }
  box.remove();
  back?.focus({ preventScroll: true });
  return ok;
}

/** Phones and some computers can hand a file straight to another app (TikTok, Instagram, WhatsApp). Needs https or localhost. */
const SHARES = (() => { try { return !!navigator.canShare?.({ files: [new File(["x"], "a.mp4", { type: "video/mp4" })] }); } catch { return false; } })();
export function Share({ url, name, text }: { url: string; name: string; text: string }) {
  const { toast } = useStore();
  const [file, setFile] = useState<File | null>(null), [busy, setBusy] = useState(false);
  useEffect(() => setFile(null), [url]);
  if (!SHARES) return null;
  const go = async () => {
    setBusy(true);
    let f = file;
    try {
      if (!f) {
        const r = await fetch(url);
        if (!r.ok) throw new Error("The clip could not be read. Render it again.");
        f = new File([await r.blob()], `${name.replace(/[\\/:*?"<>|]+/g, " ").trim().slice(0, 60) || "clip"}.mp4`, { type: "video/mp4" });
      }
      await navigator.share({ files: [f], text });
      setFile(null);
    } catch (e) {
      const why = (e as Error).name;
      if (why === "NotAllowedError" && !file && f) { setFile(f); toast("The clip is ready to share. Press Share again."); } // a large file took longer than the browser waits after a press
      else if (why !== "AbortError") toast((e as Error).message, true);
    }
    setBusy(false);
  };
  return <button type="button" className="btn icon-only quiet" disabled={busy} title="Share to another app" aria-label="Share to another app" onClick={go}><Icon n="send" /></button>;
}

export function Dialog({ title, onClose, children, foot }: { title: string; onClose: () => void; children: ReactNode; foot?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} onClose={onClose} onClick={(e) => e.target === ref.current && onClose()} aria-label={title}>
      <header><h2>{title}</h2><button type="button" className="btn icon-only quiet" aria-label="Close" onClick={onClose}><Icon n="close" /></button></header>
      <div className="dialog-body">{children}</div>
      {foot && <footer>{foot}</footer>}
    </dialog>
  );
}

/** The score, with a bar for every signal that counted. */
export function Score({ score, parts, big }: { score: number; parts: Partial<Record<Signal, number>>; big?: boolean }) {
  const on = SIGNALS.filter((s) => parts[s.id] !== undefined);
  return (
    <div className={`score ${big ? "big" : ""}`} aria-label={`Score ${score}. ${on.map((s) => `${s.name} ${parts[s.id]}`).join(", ")}`}>
      <strong>{score}</strong>
      <div className="bars" aria-hidden>
        {on.map((s) => (
          <i key={s.id} title={`${s.name}: ${parts[s.id]}. ${s.tip}`} style={{ "--c": `var(--${s.id})`, "--h": `${Math.max(6, parts[s.id]!)}%` } as React.CSSProperties}>
            {big && <em>{s.name}<b>{parts[s.id]}</b></em>}
          </i>
        ))}
      </div>
    </div>
  );
}

const REASONS: Record<string, string> = {
  ai: "Picked by AI", topic: "Matches your topic", replayed: "Among the most replayed parts", chat: "The chat went wild", secret: "Promises something few people know", mistake: "Starts from a mistake",
  howto: "Shows how it is done", story: "Opens like a story", contrast: "Challenges a common belief", stakes: "High stakes", extreme: "Strong claim",
  question: "Opens with a question", number: "Concrete number", dense: "Packed with information", emotion: "Emotionally charged", payoff: "Ends with a conclusion", intrigue: "Makes you want to hear the rest",
  steady: "Keeps the pace to the end", punchline: "Reaction at the end", complete: "Complete idea", reaction: "Laughter or applause", energy: "High-energy moment",
};
export const reasonText = (r: string[]) => r.map((x) => { const [k, n] = x.split(":"); return k === "clipped" ? (n === "1" ? "Clipped by a viewer" : `Clipped by ${n} viewers`) : REASONS[k]; }).filter(Boolean);

export const STAGE: Record<string, string> = {
  queued: "Waiting", download: "Downloading the video", prepare: "Preparing the audio", listen: "Listening and watching", find: "Picking the moments", polish: "Polishing the text", ready: "Done",
};
