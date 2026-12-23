import { createContext, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { Boot, Signal, Summary } from "./types";

export interface Store {
  boot: Boot; setBoot: (f: (b: Boot) => Boot) => void; projects: Summary[]; toast: (m: string, bad?: boolean) => void;
  /** se schimbă la fiecare eveniment al proiectului respectiv */
  live: Record<string, { summary?: Summary; renders?: Record<string, import("./types").RenderState & { dirty: boolean }>; n: number }>;
}
export const Ctx = createContext<Store>(null!);
export const useStore = () => useContext(Ctx);

export const SIGNALS: { id: Signal; name: string; tip: string }[] = [
  { id: "hook", name: "Cârlig", tip: "Cât de repede prind primele secunde: întrebări, cifre, afirmații tari." },
  { id: "flow", name: "Coerență", tip: "Începe și se termină curat, se înțelege fără restul videoului." },
  { id: "value", name: "Valoare", tip: "Informație densă, sfaturi, emoție." },
  { id: "energy", name: "Energie", tip: "Râsete, aplauze, ton ridicat, mișcare pe ecran." },
  { id: "audience", name: "Audiență", tip: "Părțile cele mai revăzute pe YouTube. Există doar la videourile cu destule vizualizări." },
];

type P = { [k: string]: ReactNode };
const D: P = {
  plus: <path d="M12 5v14M5 12h14" />, gear: <><circle cx="12" cy="12" r="3.2" /><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.2 2.2M16.2 16.2l2.2 2.2M18.4 5.6l-2.2 2.2M7.8 16.2l-2.2 2.2" /></>,
  play: <path d="M8 5l11 7-11 7z" fill="currentColor" />, pause: <path d="M8 5v14M16 5v14" strokeWidth="3" />, down: <path d="M12 4v11M7 11l5 5 5-5M5 20h14" />,
  edit: <path d="M4 20l1-4L16 5l3 3L8 19zM14 7l3 3" />, trash: <path d="M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13" />, copy: <><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M15 5H6a2 2 0 0 0-2 2v9" /></>,
  close: <path d="M6 6l12 12M18 6L6 18" />, back: <path d="M15 5l-7 7 7 7" />, search: <><circle cx="11" cy="11" r="6" /><path d="M16 16l4 4" /></>,
  cut: <><circle cx="6" cy="7" r="2.5" /><circle cx="6" cy="17" r="2.5" /><path d="M8 8.5L20 17M8 15.5L20 7" /></>, menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  brush: <path d="M4 20c3 0 5-1 5-4a2.5 2.5 0 0 1 4-1M12 14l8-9-9 8" />, stop: <rect x="6" y="6" width="12" height="12" rx="1" />, undo: <path d="M4 12a8 8 0 1 0 2.5-5.8M4 3v5h5" />, redo: <path d="M20 12a8 8 0 1 1-2.5-5.8M20 3v5h-5" />,
  up: <path d="M12 20V8M7 12l5-5 5 5M5 4h14" />, check: <path d="M5 13l4 4L19 7" />,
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

export function Slider({ label, value, min, max, step = 1, onChange, show, color }: {
  label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void; show?: (v: number) => string; color?: string;
}) {
  const id = useId();
  const pct = ((value - min) / (max - min)) * 100;
  return (
    <div className="field slider">
      <label className="label" htmlFor={id}>{label}</label>
      <output htmlFor={id}>{show ? show(value) : value}</output>
      <input id={id} type="range" min={min} max={max} step={step} value={value} style={{ "--p": `${pct}%`, "--c": color } as React.CSSProperties}
        aria-valuetext={show?.(value)} onChange={(e) => onChange(Number(e.target.value))} />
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

/** Buton care cere o a doua apăsare pentru acțiuni ireversibile. */
export function Danger({ children, confirm, onConfirm, className = "btn quiet" }: { children: ReactNode; confirm: string; onConfirm: () => void; className?: string }) {
  const [ask, setAsk] = useState(false);
  useEffect(() => {
    if (!ask) return;
    const t = setTimeout(() => setAsk(false), 3500);
    return () => clearTimeout(t);
  }, [ask]);
  return (
    <button type="button" className={`${className} ${ask ? "danger" : ""}`} onClick={() => (ask ? (setAsk(false), onConfirm()) : setAsk(true))}>
      {ask ? confirm : children}
    </button>
  );
}

export function Dialog({ title, onClose, children, foot }: { title: string; onClose: () => void; children: ReactNode; foot?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} onClose={onClose} onClick={(e) => e.target === ref.current && onClose()} aria-label={title}>
      <header><h2>{title}</h2><button type="button" className="btn icon-only quiet" aria-label="Închide" onClick={onClose}><Icon n="close" /></button></header>
      <div className="dialog-body">{children}</div>
      {foot && <footer>{foot}</footer>}
    </dialog>
  );
}

/** Scorul, cu câte o bară pentru fiecare semnal care a contat. */
export function Score({ score, parts, big }: { score: number; parts: Partial<Record<Signal, number>>; big?: boolean }) {
  const on = SIGNALS.filter((s) => parts[s.id] !== undefined);
  return (
    <div className={`score ${big ? "big" : ""}`} aria-label={`Scor ${score}. ${on.map((s) => `${s.name} ${parts[s.id]}`).join(", ")}`}>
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
  ai: "Ales de AI", topic: "Pe subiectul cerut", replayed: "Printre cele mai revăzute părți", secret: "Promite ceva ce puțini știu", mistake: "Pornește de la o greșeală",
  howto: "Arată cum se face", story: "Începe ca o poveste", contrast: "Contrazice o idee comună", stakes: "Miză mare", extreme: "Afirmație tare",
  question: "Deschide cu o întrebare", number: "Cifră concretă", dense: "Multă informație", emotion: "Încărcat emoțional", payoff: "Se încheie cu o concluzie",
  punchline: "Reacție la final", complete: "Idee completă", reaction: "Râsete sau aplauze", energy: "Moment energic",
};
export const reasonText = (r: string[]) => r.map((x) => REASONS[x]).filter(Boolean);

export const STAGE: Record<string, string> = {
  queued: "În așteptare", download: "Descarc videoul", prepare: "Pregătesc sunetul", listen: "Ascult și urmăresc", find: "Aleg momentele", polish: "Finisez textele", ready: "Gata",
};
