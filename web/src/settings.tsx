import { type ReactNode, useEffect, useRef, useState } from "react";
import { del, get, post, put } from "./api";
import { ACCENTS, canNotify, chime, setPrefs, usePrefs } from "./prefs";
import type { Preset, Recipe, Settings } from "./types";
import { Danger, Group, Icon, type NavItem, Pick, Sections, Seg, Slider, Text, Toggle, useStore } from "./ui";

type Id = "aspect" | "ai" | "youtube" | "transcriere" | "dictionar" | "performanta" | "retete" | "spatiu" | "comenzi" | "despre" | "diagnostic";
const NAV: NavItem<Id>[] = [
  { id: "aspect", name: "Aplicația", icon: "brush" }, { id: "ai", name: "Inteligență artificială", icon: "spark" }, { id: "youtube", name: "YouTube", icon: "tube" },
  { id: "transcriere", name: "Transcriere", icon: "mic" }, { id: "dictionar", name: "Dicționar", icon: "book" }, { id: "performanta", name: "Performanță", icon: "chip" },
  { id: "retete", name: "Rețete", icon: "frame" }, { id: "spatiu", name: "Spațiu pe disc", icon: "disk" }, { id: "comenzi", name: "Comenzi rapide", icon: "keys" }, { id: "despre", name: "Versiuni", icon: "info" }, { id: "diagnostic", name: "Diagnostic", icon: "pulse" },
];
const SERVER: Id[] = ["ai", "youtube", "transcriere", "dictionar", "performanta"]; // au buton de salvare; restul se aplică pe loc
const plan = ([a, b]: [string, string]) => (a === b ? a : `${a} apoi ${b}`);
interface Sys { encoder: string; device: string; models: [string, string]; models_en: [string, string]; data: string; versions: Record<string, string>; threads: number; codecs: string[] }
interface Disk { projects: { id: string; title: string; bytes: number }[]; models: number; library: number; free: number }
const ENC: Record<string, string> = { x264: "procesor", nvenc: "placa NVIDIA", videotoolbox: "cipul Apple", qsv: "Intel Quick Sync" };
const size = (b: number) => (b >= 1e9 ? `${(b / 1e9).toFixed(1).replace(".", ",")} GB` : `${Math.max(b ? 1 : 0, Math.round(b / 1e6))} MB`);

export function SettingsPage({ at }: { at?: string }) {
  const { boot, setBoot, toast } = useStore();
  const [s, setS] = useState<Settings>(boot.settings);
  const [sys, setSys] = useState<Sys | null>(null);
  const tab = NAV.find((x) => x.id === at)?.id ?? "aspect";
  const loadSys = () => get<Sys>("/api/system").then(setSys).catch(() => {});
  useEffect(() => { loadSys(); }, []);
  const up = (v: Partial<Settings>) => setS((x) => ({ ...x, ...v }));
  const dirty = JSON.stringify(s) !== JSON.stringify(boot.settings);
  const apply = (n: Settings) => { setS(n); setBoot((b) => ({ ...b, settings: n, ai: n.llm_provider === "anthropic" || (n.llm_provider === "openai" && !!(n.llm_base_url || n.has_key)) })); };
  const save = async (v: Settings = s, extra = {}) => {
    try { apply(await put<Settings>("/api/settings", { values: { ...v, ...extra } })); loadSys(); return true; } catch (e) { toast((e as Error).message, true); return false; }
  };
  const x: Part = { s, up, save, sys };
  return (
    <form className="settings" onSubmit={async (e) => { e.preventDefault(); if (await save()) toast("Setări salvate"); }}>
      <h1>Setări</h1>
      <Sections label="Setări" at={tab} go={(id) => { history.replaceState(null, "", `#/setari/${id}`); dispatchEvent(new HashChangeEvent("hashchange")); }} items={NAV}>
        <h2>{NAV.find((n) => n.id === tab)!.name}</h2>
        {tab === "aspect" && <AppPart />}
        {tab === "ai" && <AiPart {...x} />}
        {tab === "youtube" && <TubePart {...x} />}
        {tab === "transcriere" && <SpeechPart {...x} />}
        {tab === "dictionar" && <WordsPart {...x} />}
        {tab === "performanta" && <SpeedPart {...x} />}
        {tab === "retete" && <PresetsPart />}
        {tab === "spatiu" && <DiskPart />}
        {tab === "comenzi" && <KeysPart />}
        {tab === "despre" && <AboutPart sys={sys} />}
        {tab === "diagnostic" && <ReportPart />}
      </Sections>
      {(SERVER.includes(tab) || dirty) && <div className={`savebar ${dirty ? "on" : ""}`}>
        <button className="btn primary" disabled={!dirty}>Salvează</button>
        {dirty ? <button type="button" className="btn quiet" onClick={() => setS(boot.settings)}>Renunță</button> : <span className="dim">Totul e salvat.</span>}
      </div>}
    </form>
  );
}
interface Part { s: Settings; up: (v: Partial<Settings>) => void; save: (v?: Settings, extra?: object) => Promise<boolean>; sys: Sys | null }

function AppPart() {
  const p = usePrefs();
  const { toast } = useStore();
  const notify = async (v: boolean) => {
    if (v && (await Notification.requestPermission()) !== "granted") return toast("Browserul blochează notificările pentru această adresă.", true);
    setPrefs({ notify: v });
  };
  return (
    <>
      <p className="dim">Se aplică imediat și doar în browserul acesta.</p>
      <Seg label="Temă" value={p.theme} onChange={(theme) => setPrefs({ theme })} options={[{ v: "auto", t: "Ca sistemul" }, { v: "dark", t: "Întunecată" }, { v: "light", t: "Luminoasă" }]} />
      <div className="field"><span className="label" id="acc">Culoarea butoanelor</span>
        <div className="accents" role="radiogroup" aria-labelledby="acc">{ACCENTS.map(([n, c]) => <button type="button" role="radio" key={c} aria-checked={p.accent === c} aria-label={n} title={n} style={{ background: c }} onClick={() => setPrefs({ accent: c })}>{p.accent === c && <Icon n="check" />}</button>)}</div></div>
      <Seg label="Mărimea clipurilor în listă" value={p.cards} onChange={(cards) => setPrefs({ cards })} options={[{ v: "s", t: "Mici" }, { v: "m", t: "Medii" }, { v: "l", t: "Mari" }]} />
      <Toggle label="Animații" hint="Oprește-le dacă te distrag sau dacă aplicația se mișcă greu." value={p.motion === "auto"} onChange={(v) => setPrefs({ motion: v ? "auto" : "off" })} />
      <Group title="Când clipurile sunt gata">
        <div className="with-btn"><Toggle label="Sunet" hint="Două note scurte, cât timp aplicația e deschisă." value={p.sound} onChange={(sound) => setPrefs({ sound })} /><button type="button" className="btn quiet" onClick={chime}><Icon n="sound" />Ascultă</button></div>
        {canNotify() ? <Toggle label="Notificare" hint="Doar când ești în altă filă." value={p.notify} onChange={notify} />
          : <p className="hint">Notificările merg doar prin https sau pe localhost.</p>}
      </Group>
    </>
  );
}

function AiPart({ s, up, save }: Part) {
  const { boot, toast } = useStore();
  const [testing, setTesting] = useState(false);
  const test = async () => {
    setTesting(true);
    if (await save()) try { const x = await post<{ title: string }>("/api/settings/test"); toast(`AI-ul răspunde. Exemplu de titlu: ${x.title}`); } catch (e) { toast((e as Error).message, true); }
    setTesting(false);
  };
  return (
    <>
      <p className="dim">Opțional. Fără AI, clipurile se aleg cu algoritmul local, gratuit. Cu AI, un model citește transcrierea, alege după sens și scrie titluri și descrieri. Transcrierea (doar textul) se trimite la furnizorul ales.</p>
      <Seg label="Furnizor" value={s.llm_provider} onChange={(v) => up({ llm_provider: v, llm_api_key: "", llm_model: "" })} options={[{ v: "none", t: "Fără AI" }, { v: "anthropic", t: "Claude" }, { v: "openai", t: "Alt server sau local" }]} />
      {s.llm_provider !== "none" && <>
        {s.llm_provider === "openai" && <Text label="Adresa serverului" value={s.llm_base_url} onChange={(v) => up({ llm_base_url: v })} placeholder="http://localhost:11434/v1" hint="Orice server compatibil OpenAI: Ollama, LM Studio, OpenRouter, OpenAI." />}
        <Text label="Cheie API" type="password" value={s.llm_api_key} onChange={(v) => up({ llm_api_key: v })} placeholder={s.has_key && s.llm_provider === boot.settings.llm_provider ? "Cheie salvată" : s.llm_provider === "anthropic" ? (s.env_key ? "Se folosește ANTHROPIC_API_KEY" : "sk-ant-...") : "Lasă gol pentru servere locale"} hint="Se păstrează doar pe calculatorul acesta." />
        <Text label="Model" value={s.llm_model} onChange={(v) => up({ llm_model: v })} placeholder={s.llm_provider === "anthropic" ? "claude-opus-5-6" : "qwen2.5:14b"} hint={s.llm_provider === "anthropic" ? "Lasă gol pentru modelul recomandat." : undefined} />
        <div className="actions"><button type="button" className="btn" disabled={testing} onClick={test}>{testing ? "Încerc" : "Salvează și testează"}</button>
          {s.has_key && <button type="button" className="btn quiet" onClick={() => save(s, { clear_key: true })}>Șterge cheia</button>}</div>
      </>}
    </>
  );
}

function TubePart({ s, up }: Part) {
  const { setBoot, toast } = useStore();
  const file = useRef<HTMLInputElement>(null);
  // separat de formular: ce e modificat și nesalvat acolo rămâne
  const cookies = (has_cookies: boolean) => { up({ has_cookies }); setBoot((b) => ({ ...b, settings: { ...b.settings, has_cookies } })); };
  return (
    <>
      <Seg label="Calitatea descărcată" value={s.download_height} onChange={(v) => up({ download_height: v })} options={[{ v: 720, t: "720p" }, { v: 1080, t: "1080p" }, { v: 1440, t: "1440p" }, { v: 2160, t: "4K" }]} />
      <Group title="Dacă YouTube cere autentificare" hint="Se întâmplă când crede că ești robot sau la videouri cu restricție de vârstă. Ajunge una dintre variante.">
        <Pick label="Contul din browser" value={s.cookies_browser} onChange={(v) => up({ cookies_browser: v as Settings["cookies_browser"] })} options={[{ v: "", t: "Nu folosi" }, ...["chrome", "firefox", "edge", "brave", "opera", "safari"].map((x) => ({ v: x, t: x[0].toUpperCase() + x.slice(1) }))]}
          hint="Merge când Clipper rulează direct pe calculatorul tău, nu în Docker." />
        <div className="actions">
          <button type="button" className="btn" onClick={() => file.current!.click()}><Icon n="up" />{s.has_cookies ? "Înlocuiește cookies.txt" : "Încarcă cookies.txt"}</button>
          {s.has_cookies && <button type="button" className="btn quiet" onClick={async () => { try { await del("/api/cookies"); cookies(false); } catch (e) { toast((e as Error).message, true); } }}>Șterge cookies</button>}
          <input ref={file} type="file" hidden accept=".txt" onChange={async (e) => {
            const f = e.target.files?.[0]; e.target.value = "";
            if (!f) return;
            const d = new FormData(); d.append("file", f);
            try { await put("/api/cookies", d); cookies(true); toast("Cookies salvate"); } catch (x) { toast((x as Error).message, true); }
          }} />
        </div>
      </Group>
    </>
  );
}

const SpeechPart = ({ s, up, sys }: Part) => (
  <>
    <Seg label="Precizie" value={s.speech_quality} onChange={(v) => up({ speech_quality: v })} options={[{ v: "fast", t: "Rapidă" }, { v: "balanced", t: "Echilibrată" }, { v: "max", t: "Precisă" }]} />
    <Pick label="Rulează pe" value={s.device} onChange={(v) => up({ device: v })} options={[{ v: "auto", t: "Alege singur" }, { v: "cpu", t: "Procesor" }, { v: "cuda", t: "Placă NVIDIA" }]} />
    {sys && <Facts rows={[["Română și alte limbi", plan(sys.models)], ["Engleză", plan(sys.models_en)], ["Rulează acum pe", sys.device === "cuda" ? "placa NVIDIA" : "procesor"]]} />}
    <p className="hint">Modelele se descarcă singure la prima folosire. Cel mare are 1,6 GB.</p>
  </>
);

const WordsPart = ({ s, up }: Part) => (
  <>
    <Text label="Nume și termeni" multi={4} value={s.vocabulary} onChange={(v) => up({ vocabulary: v.slice(0, 600) })} placeholder="Raed Arafat, Dockge, Cluj-Napoca" hint="Ajută transcrierea să le scrie corect. Se folosește la videourile adăugate de acum înainte." />
    <Text label="Cuvinte de cenzurat" multi={4} value={s.censor_words} onChange={(v) => up({ censor_words: v.slice(0, 600) })} placeholder="cuvinte despărțite prin virgulă" hint="Se adaugă la lista de înjurături din aplicație. Cenzura se pornește din rețetă, la Sunet." />
  </>
);

const SpeedPart = ({ s, up, sys }: Part) => (
  <>
    <Pick label="Codare video" value={s.encoder} onChange={(v) => up({ encoder: v })} options={[{ v: "auto", t: "Alege singur" }, { v: "x264", t: "Procesor" }, { v: "nvenc", t: "NVIDIA" }, { v: "videotoolbox", t: "Apple" }, { v: "qsv", t: "Intel Quick Sync" }]} />
    <Slider label="Randări în paralel" value={s.render_workers} min={1} max={8} onChange={(v) => up({ render_workers: v })} />
    <p className="hint">Mai multe randări deodată ajută doar cu procesor puternic sau placă video. Dacă serverul se blochează, coboară la 1.</p>
    {sys && <Facts rows={[["Codează acum pe", ENC[sys.encoder]], ["Fire de execuție", String(sys.threads)], ["Formate disponibile", sys.codecs.map((c) => ({ h264: "H.264", hevc: "HEVC", av1: "AV1" })[c]).join(", ")]]} />}
  </>
);

function PresetsPart() {
  const { boot, setBoot, toast } = useStore();
  const mine = boot.presets.filter((p) => !p.builtin);
  const file = useRef<HTMLInputElement>(null);
  const out = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(mine.map(({ name, recipe }) => ({ name, recipe })), null, 1)], { type: "application/json" }));
    a.download = "clipper_retete.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const load = async (f: File) => {
    try {
      const list = JSON.parse(await f.text()) as { name: string; recipe: Recipe }[];
      if (!Array.isArray(list) || !list.every((x) => typeof x?.name === "string" && x.recipe)) throw new Error("Fișierul nu conține rețete Clipper.");
      let presets: Preset[] = boot.presets;
      for (const { name, recipe } of list) presets = (await post<{ presets: Preset[] }>("/api/presets", { name, recipe })).presets;
      setBoot((b) => ({ ...b, presets }));
      toast(list.length === 1 ? "Rețetă adăugată" : `${list.length} rețete adăugate`);
    } catch (e) { toast(e instanceof SyntaxError ? "Fișierul nu este JSON." : (e as Error).message, true); }
  };
  return (
    <>
      <p className="dim">{mine.length ? "Rețetele salvate de tine. Le poți muta pe alt calculator cu un fișier." : "Încă nu ai salvat nicio rețetă. Potrivește setările pe pagina de start, apoi apasă Salvează rețeta."}</p>
      {mine.length > 0 && <ul className="rows">{mine.map((p) => <li key={p.id}><span>{p.name}</span><Danger className="btn quiet" confirm="Sigur?" onConfirm={async () => { try { const x = await del<{ presets: Preset[] }>(`/api/presets/${p.id}`); setBoot((b) => ({ ...b, presets: x.presets })); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" />Șterge</Danger></li>)}</ul>}
      <div className="actions">
        {mine.length > 0 && <button type="button" className="btn" onClick={out}><Icon n="down" />Salvează într-un fișier</button>}
        <button type="button" className="btn" onClick={() => file.current!.click()}><Icon n="up" />Adaugă din fișier</button>
        <input ref={file} type="file" hidden accept=".json,application/json" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) load(f); }} />
      </div>
    </>
  );
}

function DiskPart() {
  const { toast } = useStore();
  const [d, setD] = useState<Disk | null>(null);
  const load = () => get<Disk>("/api/storage").then(setD).catch((e) => toast(e.message, true));
  useEffect(() => { load(); }, []);
  if (!d) return <p className="dim">Măsor</p>;
  const videos = d.projects.reduce((a, p) => a + p.bytes, 0), total = videos + d.models + d.library || 1, top = d.projects[0]?.bytes || 1;
  const parts: [string, number, string][] = [["Videouri și clipuri", videos, "var(--accent)"], ["Modele de transcriere", d.models, "var(--audience)"], ["Muzică și logouri", d.library, "var(--value)"]];
  return (
    <>
      <div className="disk"><p><strong>{size(total)}</strong> folosiți, {size(d.free)} liberi</p>
        <div className="disk-bar" aria-hidden>{parts.map(([n, b, c]) => <i key={n} style={{ flexGrow: b / total, background: c }} />)}</div>
        <ul>{parts.map(([n, b, c]) => <li key={n}><i style={{ background: c }} />{n}<span className="dim">{size(b)}</span></li>)}</ul></div>
      {d.projects.length > 0 && <Group title="Videouri">
        <ul className="rows">{d.projects.map((p) => <li key={p.id} style={{ "--w": `${(p.bytes / top) * 100}%` } as React.CSSProperties} className="sized"><a href={`#/p/${p.id}`}>{p.title}</a><span className="dim">{size(p.bytes)}</span>
          <Danger className="btn quiet" confirm="Sigur ștergi?" onConfirm={async () => { try { await del(`/api/projects/${p.id}`); await load(); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" />Șterge</Danger></li>)}</ul>
        <p className="hint">Ștergerea scoate videoul sursă și toate clipurile lui.</p>
      </Group>}
    </>
  );
}

const KEYS: [string, [string[], string][]][] = [
  ["Oriunde", [[["N"], "Video nou"], [[","], "Setări"], [["?"], "Lista aceasta"]]],
  ["În editor", [[["Spațiu"], "Redă sau pune pauză"], [["←", "→"], "O secundă înapoi sau înainte"], [["I"], "Clipul începe aici"], [["O"], "Clipul se termină aici"], [["J", "K"], "Clipul anterior sau următor"], [["Ctrl", "Z"], "Anulează ultima modificare"]]],
  ["Pe textul clipului", [[["Enter"], "Corectează cuvântul"], [["Delete"], "Taie sau pune la loc"], [["Shift", "clic"], "Alege până la cuvântul apăsat"]]],
];
const KeysPart = () => <>{KEYS.map(([t, rows]) => <Group key={t} title={t}><dl className="keys">{rows.map(([k, what]) => <div key={what}><dt>{k.map((x) => <kbd key={x}>{x}</kbd>)}</dt><dd>{what}</dd></div>)}</dl></Group>)}</>;

function AboutPart({ sys }: { sys: Sys | null }) {
  if (!sys) return <p className="dim">Se încarcă</p>;
  const old = parseInt(sys.versions.ffmpeg) < 7;
  return (
    <>
      {old && <div className="notice"><p>Folosești ffmpeg {sys.versions.ffmpeg}, o versiune veche. {"În Docker, apasă Deploy în Dockge ca să se construiască imaginea nouă. Instalat direct, actualizează ffmpeg din sistem."}</p></div>}
      <Facts rows={Object.entries(sys.versions)} />
      <p className="hint">Datele tale sunt în <code>{sys.data}</code>.</p>
    </>
  );
}
function ReportPart() {
  const { toast } = useStore();
  const [t, setT] = useState("");
  const box = useRef<HTMLPreElement>(null);
  const load = async () => {
    try { const r = await fetch("/api/report"); if (!r.ok) throw 0; setT(await r.text()); } catch { toast("Raportul nu poate fi citit acum.", true); }
  };
  useEffect(() => { load(); }, []);
  useEffect(() => { box.current?.scrollTo(0, 1e9); }, [t]);
  const save = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([t], { type: "text/plain" }));
    a.download = "clipper_raport.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const copy = async () => {
    try { await navigator.clipboard.writeText(t); toast("Raport copiat"); } catch { save(); } // fără https, browserul nu lasă copierea
  };
  return (
    <>
      <p className="dim">Dacă ceva nu merge, aici scrie ce s-a întâmplat. Raportul nu conține chei sau parole, dar apar linkurile videourilor prelucrate.</p>
      <div className="actions"><button type="button" className="btn primary" disabled={!t} onClick={copy}>Copiază raportul</button><button type="button" className="btn" disabled={!t} onClick={save}><Icon n="down" />Salvează</button><button type="button" className="btn quiet" onClick={load}><Icon n="redo" />Actualizează</button></div>
      <pre className="report" ref={box} tabIndex={0} aria-label="Raport">{t || "Se citește"}</pre>
    </>
  );
}
const Facts = ({ rows }: { rows: [string, ReactNode][] }) => <dl className="facts">{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
