import { Fragment, useRef, useState } from "react";
import { clock, del, parseClock, upload } from "./api";
import type { Asset, Recipe, Section } from "./types";
import { lookMatrix, Person } from "./preview";
import { ColorField, Group, Icon, Pick, Sections, Seg, SIGNALS, Slider, Text, Toggle, useStore } from "./ui";

export type Change = <S extends Section>(s: S, v: Partial<Recipe[S]>) => void;
type Tab = "pick" | "algo" | "frame" | "look" | "captions" | "hook" | "cuts" | "audio" | "brand" | "export";
const TABS: { id: Tab; name: string; icon: string; of: Section }[] = [
  { id: "pick", name: "Clipuri", icon: "count", of: "find" }, { id: "algo", name: "Algoritm", icon: "target", of: "find" }, { id: "frame", name: "Cadru", icon: "frame", of: "frame" },
  { id: "look", name: "Culoare", icon: "drop", of: "look" }, { id: "captions", name: "Subtitrări", icon: "text", of: "captions" }, { id: "hook", name: "Titlu", icon: "title", of: "hook" },
  { id: "cuts", name: "Tăieturi", icon: "cut", of: "cuts" }, { id: "audio", name: "Sunet", icon: "sound", of: "audio" }, { id: "brand", name: "Marcă", icon: "badge", of: "brand" },
  { id: "export", name: "Export", icon: "box", of: "export" },
];
const PICK_KEYS = ["count_mode", "count", "min_len", "max_len", "prefer", "range_start", "range_end", "skip_start", "skip_end", "min_score", "spread"];
const pct = (v: number) => `${Math.round(v * 100)}%`;
const sec = (v: number) => (v >= 60 ? `${Math.floor(v / 60)} min${v % 60 ? ` ${Math.round(v % 60)} s` : ""}` : `${v} s`);

export const LOOKS: { name: string; v: Partial<Recipe["captions"]> }[] = [
  { name: "Evidențiat", v: { animation: "highlight", font: "Montserrat ExtraBold", size: 3.9, color: "#FFFFFF", accent: "#FFD23F", outline: "#000000", outline_width: 6, uppercase: true, max_words: 4, pop: true } },
  { name: "Casetă", v: { animation: "box", font: "Poppins ExtraBold", size: 3.4, color: "#FFFFFF", accent: "#6C5CE7", outline: "#000000", outline_width: 4, uppercase: false, max_words: 5, pop: true } },
  { name: "Un cuvânt", v: { animation: "word", font: "Anton", size: 6.6, color: "#FFFFFF", accent: "#FF5A4E", outline: "#000000", outline_width: 7, uppercase: true, keywords: true, pop: true } },
  { name: "Pe rând", v: { animation: "reveal", font: "Archivo Black", size: 3.6, color: "#FFFFFF", accent: "#35CDB0", outline: "#101418", outline_width: 5, uppercase: false, keywords: true, max_words: 6, pop: false } },
  { name: "Benzi desenate", v: { animation: "highlight", font: "Bangers", size: 5, color: "#FFFFFF", accent: "#3DF2A0", outline: "#1B1030", outline_width: 8, uppercase: true, max_words: 4, pop: true } },
  { name: "Discret", v: { animation: "plain", font: "Inter", size: 2.7, color: "#FFFFFF", accent: "#FFFFFF", outline: "#000000", outline_width: 3, uppercase: false, punctuation: true, max_words: 8, pop: false } },
  { name: "Afiș", v: { animation: "highlight", font: "Bebas Neue", size: 5.6, color: "#FFFFFF", accent: "#FF9D4D", outline: "#101418", outline_width: 5, uppercase: true, max_words: 4, spacing: 2, pop: true } },
  { name: "Cinema", v: { animation: "plain", font: "Oswald", size: 3.4, color: "#FFF6E4", accent: "#FFF6E4", outline: "#000000", outline_width: 2, uppercase: true, max_words: 6, spacing: 4, lines: 1, pop: false } },
  { name: "Jucăuș", v: { animation: "box", font: "Baloo 2 ExtraBold", size: 4.2, color: "#FFFFFF", accent: "#E8437A", outline: "#3A0F22", outline_width: 5, uppercase: false, max_words: 4, pop: true } },
  { name: "Știri", v: { animation: "reveal", font: "Barlow Condensed ExtraBold", size: 4.6, color: "#FFFFFF", accent: "#6DB5FF", outline: "#0A1A2A", outline_width: 5, uppercase: true, max_words: 6, lines: 2, pop: false } },
];
type LookV = Recipe["look"];
export const COLORS: { name: string; v: LookV }[] = [
  { name: "Naturală", v: { brightness: 0, contrast: 1, saturation: 1, warmth: 0, sharpen: 0 } },
  { name: "Vie", v: { brightness: 0.01, contrast: 1.08, saturation: 1.3, warmth: 0, sharpen: 0.25 } },
  { name: "Cinema", v: { brightness: -0.02, contrast: 1.18, saturation: 0.86, warmth: 0.2, sharpen: 0 } },
  { name: "Caldă", v: { brightness: 0.02, contrast: 1.02, saturation: 1.1, warmth: 0.55, sharpen: 0 } },
  { name: "Rece", v: { brightness: 0, contrast: 1.06, saturation: 0.95, warmth: -0.5, sharpen: 0 } },
  { name: "Luminoasă", v: { brightness: 0.07, contrast: 1.04, saturation: 1.06, warmth: 0.05, sharpen: 0 } },
  { name: "Alb-negru", v: { brightness: 0, contrast: 1.15, saturation: 0, warmth: 0, sharpen: 0.15 } },
];
const sameLook = (a: LookV, b: LookV) => (Object.keys(a) as (keyof LookV)[]).every((k) => Math.abs(a[k] - b[k]) < 1e-6);

const LAYOUTS: Record<string, string> = { auto: "automat", follow: "urmărește vorbitorul", split: "doi vorbitori", stack: "cameră și ecran", fit: "imaginea întreagă", center: "pe centru", manual: "ales manual" };
const GENRE: Record<string, string> = { auto: "Detectează singur", talk: "Podcast, interviu", tutorial: "Tutorial, educațional", story: "Povești, vlog", comedy: "Comedie", gaming: "Gaming, stream", sport: "Sport" };
const CODEC: Record<string, string> = { h264: "H.264", hevc: "HEVC", av1: "AV1" };

/** O linie despre fiecare secțiune, ca întreaga rețetă să se vadă fără să deschizi nimic. */
function note(t: Tab, r: Recipe): string {
  const f = r.find, a = r.audio, b = r.brand, c = r.cuts;
  switch (t) {
    case "pick": return `${f.count_mode === "fixed" ? `${f.count} clipuri` : "Câte merită"}, ${short(f.min_len)}–${short(f.max_len)}`;
    case "algo": return f.query.trim() ? `Caută: ${f.query.trim()}` : GENRE[f.genre];
    case "frame": return `${r.frame.aspect}, ${LAYOUTS[r.frame.layout]}`;
    case "look": return COLORS.find((x) => sameLook(x.v, r.look))?.name ?? "Personalizată";
    case "captions": return r.captions.enabled ? r.captions.font.replace(" ExtraBold", "") : "Fără text";
    case "hook": return !r.hook.enabled ? "Oprit" : r.hook.seconds ? `Primele ${r.hook.seconds} s` : "Tot clipul";
    case "cuts": return [c.remove_silence && "fără pauze", c.remove_fillers && "fără bâlbe", c.speed !== 1 && `${c.speed.toFixed(2)}×`].filter(Boolean).join(", ") || "Nimic tăiat";
    case "audio": return [a.normalize ? `${a.loudness} LUFS` : "volum original", a.clean > 0 && "curățat", a.music && "muzică"].filter(Boolean).join(", ");
    case "brand": return [b.handle.trim(), b.logo && "logo", b.progress && "bară", b.disclosure.trim()].filter(Boolean).join(", ") || "Nimic adăugat";
    case "export": return `${CODEC[r.export.codec]}, ${r.frame.height}p`;
  }
}
const short = (v: number) => (v >= 60 && v % 60 === 0 ? `${v / 60} min` : `${v} s`);

export function RecipeEditor({ r, set, skipFind, initial }: { r: Recipe; set: Change; skipFind?: boolean; initial?: Section }) {
  const { boot } = useStore();
  const tabs = skipFind ? TABS.filter((t) => t.of !== "find") : TABS;
  const [tab, setTab] = useState<Tab>((initial as Tab) ?? tabs[0].id);
  const [round, setRound] = useState(0);
  const now = TABS.find((t) => t.id === tab)!;
  // câmpurile acestei secțiuni care diferă de valorile implicite
  const diff = (t: (typeof TABS)[number]) => {
    const base = boot.defaults[t.of] as Record<string, unknown>, mine = r[t.of] as Record<string, unknown>;
    return Object.fromEntries(Object.keys(base).filter((k) => (t.of !== "find" || PICK_KEYS.includes(k) === (t.id === "pick")) && JSON.stringify(base[k]) !== JSON.stringify(mine[k])).map((k) => [k, base[k]]));
  };
  const back = diff(now);
  return (
    <Sections label="Rețeta" at={tab} go={setTab} items={tabs.map((t) => ({ id: t.id, name: t.name, icon: t.icon, note: note(t.id, r), changed: Object.keys(diff(t)).length > 0 }))}>
      <div className="panel-head"><h2>{now.name}</h2>
        {Object.keys(back).length > 0 && <button type="button" className="btn quiet" onClick={() => { set(now.of, structuredClone(back)); setRound(round + 1); }}><Icon n="undo" />Valori implicite</button>}</div>
      <Fragment key={round}>
        {tab === "pick" && <PickTab r={r} set={set} />}
        {tab === "algo" && <AlgoTab r={r} set={set} />}
        {tab === "frame" && <FrameTab r={r} set={set} />}
        {tab === "look" && <LookTab r={r} set={set} />}
        {tab === "captions" && <CaptionsTab r={r} set={set} />}
        {tab === "hook" && <HookTab r={r} set={set} />}
        {tab === "cuts" && <CutsTab r={r} set={set} />}
        {tab === "audio" && <AudioTab r={r} set={set} />}
        {tab === "brand" && <BrandTab r={r} set={set} />}
        {tab === "export" && <ExportTab r={r} set={set} />}
      </Fragment>
    </Sections>
  );
}
type T = { r: Recipe; set: Change };

const LENGTHS = [{ t: "Scurt", a: 10, b: 25 }, { t: "Standard", a: 20, b: 60 }, { t: "Peste un minut", a: 61, b: 120 }, { t: "Lung", a: 120, b: 420 }];

export function CountAndLength({ r, set }: T) {
  const f = r.find;
  return (
    <>
      <div className="row-fields">
        <Seg label="Câte clipuri" value={f.count_mode} onChange={(v) => set("find", { count_mode: v })}
          options={[{ v: "auto", t: "Câte merită", tip: "Se oprește când momentele rămase sunt vizibil mai slabe" }, { v: "fixed", t: "Număr fix" }]} />
        {f.count_mode === "fixed" && <Slider label="Număr" value={f.count} min={1} max={30} onChange={(v) => set("find", { count: v })} />}
      </div>
      <Seg label="Durata unui clip" value={LENGTHS.find((l) => l.a === f.min_len && l.b === f.max_len)?.t ?? ""} onChange={(v) => { const l = LENGTHS.find((x) => x.t === v)!; set("find", { min_len: l.a, max_len: l.b }); }}
        options={LENGTHS.map((l) => ({ v: l.t, t: l.t, tip: `${sec(l.a)} – ${sec(l.b)}` }))} />
      <div className="row-fields">
        <Slider label="Minim" value={f.min_len} min={5} max={300} step={f.min_len >= 60 ? 5 : 1} show={sec} onChange={(v) => set("find", { min_len: v, max_len: Math.max(f.max_len, v + 5) })} />
        <Slider label="Maxim" value={f.max_len} min={10} max={600} step={f.max_len >= 60 ? 5 : 1} show={sec} onChange={(v) => set("find", { max_len: v, min_len: Math.min(f.min_len, Math.max(5, v - 5)) })} />
      </div>
    </>
  );
}

function PickTab({ r, set }: T) {
  const f = r.find;
  return (
    <>
      <Group><CountAndLength r={r} set={set} />
        <Seg label="Lungimea preferată" value={f.prefer} onChange={(v) => set("find", { prefer: v })} options={[
          { v: "short", t: "Mai scurte", tip: "Înclină spre minim" }, { v: "auto", t: "Unde iese mai bine", tip: "Preferă ușor 22–50 de secunde" }, { v: "long", t: "Mai lungi", tip: "Înclină spre maxim" }]} />
      </Group>
      <Group title="Cât de exigent">
        <div className="row-fields">
          <Slider label="Scor minim" value={f.min_score} min={0} max={90} step={5} show={(v) => (v ? String(v) : "oricât")} onChange={(v) => set("find", { min_score: v })} />
          <Slider label="Varietate" value={f.spread} min={0} max={1} step={0.1} show={pct} onChange={(v) => set("find", { spread: v })} />
        </div>
      </Group>
      <Group title="Din ce parte a videoului">
        <div className="row-fields">
          <Slider label="Sari peste intro" value={f.skip_start} min={0} max={600} step={5} show={(v) => (v ? sec(v) : "nu")} onChange={(v) => set("find", { skip_start: v })} />
          <Slider label="Sari peste final" value={f.skip_end} min={0} max={600} step={5} show={(v) => (v ? sec(v) : "nu")} onChange={(v) => set("find", { skip_end: v })} />
        </div>
        <Span r={r} set={set} />
      </Group>
    </>
  );
}

function AlgoTab({ r, set }: T) {
  const f = r.find;
  const { boot } = useStore();
  return (
    <>
      <Group>
        <Pick label="Tip de conținut" value={f.genre} onChange={(v) => set("find", { genre: v })} options={Object.entries(GENRE).map(([v, t]) => ({ v, t }))} />
        <Text label="Caută ceva anume" value={f.query} onChange={(v) => set("find", { query: v })} placeholder="bani, investiții, greșeli la început"
          hint={boot.ai ? "Descrie în cuvintele tale ce momente vrei." : "Cuvinte sau subiecte. Cu AI pornit în Setări poți scrie și descrieri libere."} />
        <Text label="Ocolește" value={f.avoid} onChange={(v) => set("find", { avoid: v })} placeholder="politică, numele unui invitat" hint="Reclamele și îndemnurile la abonare sunt ocolite oricum." />
      </Group>
      <Group title="Ce contează la alegere">
        {SIGNALS.map((s) => <div className="signal" key={s.id}><Slider label={s.name} color={`var(--${s.id})`} value={f.weights[s.id]} min={0} max={2} step={0.25}
          show={(v) => (v === 0 ? "ignorat" : v < 1 ? "mai puțin" : v === 1 ? "normal" : v < 2 ? "mai mult" : "dublu")}
          onChange={(v) => set("find", { weights: { ...f.weights, [s.id]: v } })} /><small className="hint">{s.tip}</small></div>)}
      </Group>
      <Group title="Transcriere">
        <Pick label="Limba vorbită" value={f.language} onChange={(v) => set("find", { language: v })} options={[
          { v: "auto", t: "Detectează singur" }, { v: "ro", t: "Română" }, { v: "en", t: "Engleză" }, { v: "es", t: "Spaniolă" }, { v: "it", t: "Italiană" }, { v: "fr", t: "Franceză" },
          { v: "de", t: "Germană" }, { v: "pt", t: "Portugheză" }, { v: "hu", t: "Maghiară" }, { v: "ru", t: "Rusă" }, { v: "uk", t: "Ucraineană" }, { v: "tr", t: "Turcă" }, { v: "pl", t: "Poloneză" }]} />
        {boot.ai && <Toggle label="Folosește AI" hint="Modelul citește transcrierea și alege după sens. Restul semnalelor rămân în calcul." value={f.use_llm} onChange={(v) => set("find", { use_llm: v })} />}
      </Group>
    </>
  );
}

function Span({ r, set }: T) {
  const f = r.find;
  const [a, setA] = useState(f.range_start ? clock(f.range_start) : ""), [b, setB] = useState(f.range_end ? clock(f.range_end) : "");
  const wrong = (v: string) => v.trim() !== "" && parseClock(v) === null;
  return (
    <>
      <div className="row-fields">
        <Text label="Caută de la" value={a} placeholder="0:00" onChange={(v) => { setA(v); const t = parseClock(v); if (!v.trim() || t !== null) set("find", { range_start: t ?? 0 }); }} />
        <Text label="până la" value={b} placeholder="final" onChange={(v) => { setB(v); const t = parseClock(v); if (!v.trim() || t !== null) set("find", { range_end: t ?? 0 }); }} />
      </div>
      {(wrong(a) || wrong(b)) && <small className="hint warn">Scrie timpul ca 1:30 sau 1:02:03.</small>}
    </>
  );
}

function LookTab({ r, set }: T) {
  const k = r.look;
  const signed = (v: number) => (v ? `${v > 0 ? "+" : ""}${Math.round(v * 100)}` : "0");
  return (
    <>
      <div className="swatches">
        {COLORS.map((c) => <button type="button" key={c.name} aria-pressed={sameLook(c.v, k)} onClick={() => set("look", c.v)}>
          <span><Person id={`c-${c.name}`} matrix={lookMatrix(c.v)} /></span>{c.name}</button>)}
      </div>
      <Group title="Reglaje">
        <div className="row-fields">
          <Slider label="Luminozitate" value={k.brightness} zero={0} min={-0.3} max={0.3} step={0.01} show={signed} onChange={(v) => set("look", { brightness: v })} />
          <Slider label="Contrast" value={k.contrast} zero={1} min={0.5} max={1.6} step={0.02} show={(v) => signed(v - 1)} onChange={(v) => set("look", { contrast: v })} />
          <Slider label="Saturație" value={k.saturation} zero={1} min={0} max={2} step={0.02} show={(v) => (v ? signed(v - 1) : "alb-negru")} onChange={(v) => set("look", { saturation: v })} />
          <Slider label="Temperatură" value={k.warmth} zero={0} min={-1} max={1} step={0.05} show={(v) => (v ? `${signed(v)} ${v > 0 ? "cald" : "rece"}` : "neutră")} onChange={(v) => set("look", { warmth: v })} />
        </div>
        <Slider label="Claritate" value={k.sharpen} min={0} max={1} step={0.05} show={(v) => (v ? pct(v) : "fără")} onChange={(v) => set("look", { sharpen: v })} />
        <small className="hint">Culorile textului și ale logoului nu se schimbă. Claritatea se vede abia după randare. Dublu clic pe un reglaj îl aduce la zero.</small>
      </Group>
    </>
  );
}

const NAMES = [["{nr}", "număr"], ["{titlu}", "titlu"], ["{scor}", "scor"], ["{sursa}", "numele videoului"], ["{data}", "data"]];
function ExportTab({ r, set }: T) {
  const x = r.export, f = r.frame;
  const sample: Record<string, string> = { nr: "01", titlu: "Greșeala_de_la_început", scor: "87", sursa: "Podcast_12", data: "2027-01-15" };
  return (
    <>
      <Group title="Video">
        <Seg label="Rezoluție" value={f.height} onChange={(v) => set("frame", { height: v })} options={[{ v: 1080, t: "1080p" }, { v: 720, t: "720p", tip: "De două ori mai rapid" }]} />
        <Seg label="Cadre pe secundă" value={f.fps} onChange={(v) => set("frame", { fps: v })} options={[{ v: 0, t: "Ca sursa" }, { v: 24, t: "24" }, { v: 30, t: "30" }, { v: 60, t: "60" }]} />
        <Seg label="Codec" value={x.codec} onChange={(v) => set("export", { codec: v })} options={[{ v: "h264", t: "H.264", tip: "Merge peste tot" }, { v: "hevc", t: "HEVC", tip: "Fișiere mai mici, randare mai lentă" }, { v: "av1", t: "AV1", tip: "Cele mai mici fișiere, dispozitive noi" }]} />
        <small className="hint">{x.codec === "h264" ? "Merge pe orice platformă și orice telefon." : x.codec === "hevc" ? "Fișiere mai mici, dar unele browsere nu îl redau și randarea durează mai mult." : "Cele mai mici fișiere. Telefoanele mai vechi și unele editoare nu îl deschid."}</small>
        <Seg label="Calitate" value={x.quality} onChange={(v) => set("export", { quality: v })} options={[{ v: "small", t: "Fișier mic" }, { v: "balanced", t: "Echilibrată" }, { v: "high", t: "Maximă" }]} />
        <Seg label="Sunet, kbps" value={x.audio_kbps} onChange={(v) => set("export", { audio_kbps: v })} options={[128, 160, 192, 256].map((v) => ({ v, t: String(v) }))} />
      </Group>
      <Group title="Fișiere">
        <Text label="Numele fișierelor" value={x.name} onChange={(v) => set("export", { name: v.slice(0, 80) })} placeholder="{nr}_{titlu}"
          hint={`Exemplu: ${x.name.replace(/\{(\w+)\}/g, (_, k) => sample[k] ?? "").trim().replace(/\s+/g, "_") || "clip"}.mp4`} />
        <div className="chips">{NAMES.map(([k, t]) => <button type="button" key={k} className="chip small" onClick={() => set("export", { name: `${x.name}${x.name && !/[_\-\s]$/.test(x.name) ? "_" : ""}${k}`.slice(0, 80) })}><Icon n="plus" />{t}</button>)}</div>
        <Toggle label="Pune subtitrările în arhivă" hint="Fișier SRT lângă fiecare clip, pentru YouTube și editoare video." value={x.srt} onChange={(v) => set("export", { srt: v })} />
        <Toggle label="Pune textul postării în arhivă" hint="Titlu, descriere și hashtaguri, gata de copiat." value={x.txt} onChange={(v) => set("export", { txt: v })} />
      </Group>
    </>
  );
}

function FrameTab({ r, set }: T) {
  const f = r.frame;
  return (
    <>
      <Seg label="Format" value={f.aspect} onChange={(v) => set("frame", { aspect: v })} options={[
        { v: "9:16", t: "9:16", tip: "TikTok, Reels, Shorts" }, { v: "4:5", t: "4:5", tip: "Feed Instagram" }, { v: "1:1", t: "1:1" }, { v: "16:9", t: "16:9", tip: "YouTube" }]} />
      <Pick label="Încadrare" value={f.layout} onChange={(v) => set("frame", { layout: v })} options={[
        { v: "auto", t: "Automată, după fiecare scenă" }, { v: "follow", t: "Urmărește vorbitorul" }, { v: "split", t: "Doi vorbitori, unul sub altul" },
        { v: "stack", t: "Cameră sus, joc sau ecran jos" }, { v: "fit", t: "Imaginea întreagă, cu fundal" }, { v: "center", t: "Decupaj pe centru" }, { v: "manual", t: "Aleg eu punctul" }]} />
      {(f.layout === "manual" || f.layout === "stack") && <Slider label="Poziție stânga-dreapta" value={f.focus_x} min={0} max={1} step={0.01} show={pct} onChange={(v) => set("frame", { focus_x: v })} />}
      {f.layout === "manual" && f.zoom > 1 && <Slider label="Poziție sus-jos" value={f.focus_y} min={0} max={1} step={0.01} show={pct} onChange={(v) => set("frame", { focus_y: v })} />}
      {f.layout === "stack" && <Slider label="Cât ocupă camera" value={f.cam_share} min={0.2} max={0.6} step={0.02} show={pct} onChange={(v) => set("frame", { cam_share: v })} />}
      <Slider label="Apropiere" value={f.zoom} min={1} max={3} step={0.05} show={(v) => `${v.toFixed(2)}×`} onChange={(v) => set("frame", { zoom: v })} />
      <Slider label="Zoom alternant pe propoziții" value={f.punch} min={0} max={0.4} step={0.02} show={(v) => (v ? `+${Math.round(v * 100)}%` : "oprit")} onChange={(v) => set("frame", { punch: v })} />
      <Toggle label="Taie benzile negre" hint="Doar dacă fac parte din videoul sursă." value={f.trim_bars} onChange={(v) => set("frame", { trim_bars: v })} />
      {f.layout === "auto" && <Seg label="Când nu e nicio față" value={f.empty} onChange={(v) => set("frame", { empty: v })} options={[{ v: "blur", t: "Imaginea întreagă" }, { v: "crop", t: "Decupaj pe acțiune" }]} />}
      <div className="row-fields">
        <Seg label="Fundal" value={f.background} onChange={(v) => set("frame", { background: v })} options={[{ v: "blur", t: "Blur" }, { v: "color", t: "Culoare" }]} />
        {f.background === "color" && <ColorField label="Culoarea fundalului" value={f.background_color} onChange={(v) => set("frame", { background_color: v })} />}
      </div>
    </>
  );
}

function CaptionsTab({ r, set }: T) {
  const c = r.captions;
  const { boot } = useStore();
  const fonts = boot.fonts.map((f) => ({ v: f.name, t: f.name.replace(" ExtraBold", ""), font: f.name }));
  return (
    <>
      <Toggle label="Subtitrări pe video" value={c.enabled} onChange={(v) => set("captions", { enabled: v })} />
      {c.enabled && <>
        <div className="field"><span className="label">Stil</span>
          <div className="looks">
            {LOOKS.map((l) => (
              <button type="button" key={l.name} className="look" aria-pressed={l.v.font === c.font && l.v.animation === c.animation && l.v.accent === c.accent} onClick={() => set("captions", { keywords: false, punctuation: false, spacing: 0, lines: 2, ...l.v })}>
                <span style={{ fontFamily: `"${l.v.font}"`, textTransform: l.v.uppercase ? "uppercase" : "none", letterSpacing: (l.v.spacing ?? 0) / 4, fontSize: l.v.animation === "word" ? 26 : l.v.size! > 4.4 ? 22 : l.v.animation === "plain" ? 15 : 17 }}>
                  {l.v.animation === "box" ? <>Așa <mark style={{ background: l.v.accent }}>arată</mark></> : l.v.animation === "word" ? "Așa" : <>Așa <b style={{ color: l.v.accent }}>arată</b></>}
                </span>{l.name}
              </button>
            ))}
          </div>
        </div>
        <div className="row-fields">
          <Pick label="Font" value={c.font} options={fonts} onChange={(v) => set("captions", { font: v })} />
          <Pick label="Animație" value={c.animation} onChange={(v) => set("captions", { animation: v })} options={[
            { v: "highlight", t: "Cuvântul rostit, colorat" }, { v: "box", t: "Cuvântul rostit, în casetă" }, { v: "word", t: "Un cuvânt pe rând" }, { v: "reveal", t: "Cuvintele apar pe rând" }, { v: "plain", t: "Fără animație" }]} />
        </div>
        <div className="row-fields">
          <Slider label="Mărime" value={c.size} min={1.5} max={10} step={0.1} show={(v) => v.toFixed(1)} onChange={(v) => set("captions", { size: v })} />
          <Slider label="Înălțime pe ecran" value={c.y} min={0.05} max={0.95} step={0.01} show={(v) => (v < 0.35 ? "sus" : v > 0.65 ? "jos" : "mijloc") + ` ${pct(v)}`} onChange={(v) => set("captions", { y: v })} />
        </div>
        <div className="row-fields">
          {c.animation !== "word" && <Slider label="Cuvinte pe ecran" value={c.max_words} min={1} max={12} onChange={(v) => set("captions", { max_words: v })} />}
          <Slider label="Spațiu între litere" value={c.spacing} zero={0} min={-3} max={12} step={0.5} show={(v) => (v ? String(v) : "normal")} onChange={(v) => set("captions", { spacing: v })} />
        </div>
        {c.animation !== "word" && <Seg label="Rânduri" value={c.lines} onChange={(v) => set("captions", { lines: v })} options={[{ v: 1, t: "Unul" }, { v: 2, t: "Cel mult două" }]} />}
        <div className="colors">
          <ColorField label="Text" value={c.color} onChange={(v) => set("captions", { color: v })} />
          <ColorField label="Accent" value={c.accent} onChange={(v) => set("captions", { accent: v })} />
          <ColorField label="Contur" value={c.outline} onChange={(v) => set("captions", { outline: v })} />
        </div>
        <div className="row-fields">
          <Slider label="Contur" value={c.outline_width} min={0} max={20} show={(v) => (v ? String(v) : "fără")} onChange={(v) => set("captions", { outline_width: v })} />
          <Slider label="Umbră" value={c.shadow} min={0} max={12} show={(v) => (v ? String(v) : "fără")} onChange={(v) => set("captions", { shadow: v })} />
        </div>
        <Toggle label="Majuscule" value={c.uppercase} onChange={(v) => set("captions", { uppercase: v })} />
        <Toggle label="Efect de apariție" value={c.pop} onChange={(v) => set("captions", { pop: v })} />
        <Toggle label="Colorează cuvintele importante" value={c.keywords} onChange={(v) => set("captions", { keywords: v })} />
        <Toggle label="Păstrează punctuația" value={c.punctuation} onChange={(v) => set("captions", { punctuation: v })} />
        <Toggle label="Pe linia dintre panouri" hint="Când ecranul e împărțit în două, textul nu acoperă fețele." value={c.smart} onChange={(v) => set("captions", { smart: v })} />
      </>}
    </>
  );
}

function HookTab({ r, set }: T) {
  const h = r.hook;
  const { boot } = useStore();
  return (
    <>
      <Toggle label="Titlu la început" hint="Scris automat din ce se spune în clip. Îl poți schimba la fiecare." value={h.enabled} onChange={(v) => set("hook", { enabled: v })} />
      {h.enabled && <>
        <Slider label="Cât rămâne pe ecran" value={h.seconds} min={0} max={15} step={0.5} show={(v) => (v ? `${v} s` : "tot clipul")} onChange={(v) => set("hook", { seconds: v })} />
        <Toggle label="Majuscule" value={h.uppercase} onChange={(v) => set("hook", { uppercase: v })} />
        <Pick label="Font" value={h.font} options={boot.fonts.map((f) => ({ v: f.name, t: f.name.replace(" ExtraBold", ""), font: f.name }))} onChange={(v) => set("hook", { font: v })} />
        <div className="row-fields">
          <Slider label="Mărime" value={h.size} min={1.2} max={7} step={0.1} show={(v) => v.toFixed(1)} onChange={(v) => set("hook", { size: v })} />
          <Slider label="Înălțime pe ecran" value={h.y} min={0.03} max={0.95} step={0.01} show={pct} onChange={(v) => set("hook", { y: v })} />
        </div>
        <div className="colors"><ColorField label="Text" value={h.color} onChange={(v) => set("hook", { color: v })} /><ColorField label="Fundal" value={h.box} onChange={(v) => set("hook", { box: v })} /></div>
      </>}
    </>
  );
}

function CutsTab({ r, set }: T) {
  const c = r.cuts;
  return (
    <>
      <Toggle label="Scoate pauzele" hint="Ritmul crește fără să se piardă din ce se spune." value={c.remove_silence} onChange={(v) => set("cuts", { remove_silence: v })} />
      {c.remove_silence && <Slider label="Taie pauzele mai lungi de" value={c.max_pause} min={0.15} max={2} step={0.05} show={(v) => `${v.toFixed(2)} s`} onChange={(v) => set("cuts", { max_pause: v })} />}
      {c.remove_silence && <Slider label="Respirație lângă cuvinte" value={c.breath} min={0.02} max={0.4} step={0.01} show={(v) => (v < 0.08 ? "tăios" : v > 0.2 ? "relaxat" : "natural") + ` ${v.toFixed(2)} s`} onChange={(v) => set("cuts", { breath: v })} />}
      <Toggle label="Scoate bâlbele" hint="„ăă”, „îî”, „um”, „uh”" value={c.remove_fillers} onChange={(v) => set("cuts", { remove_fillers: v })} />
      <Slider label="Viteză" value={c.speed} min={0.5} max={2} step={0.05} show={(v) => `${v.toFixed(2)}×`} onChange={(v) => set("cuts", { speed: v })} />
      <Slider label="Stingere la final" value={c.fade_out} min={0} max={2} step={0.1} show={(v) => (v ? `${v.toFixed(1)} s` : "fără")} onChange={(v) => set("cuts", { fade_out: v })} />
    </>
  );
}

function AssetPick({ kind, value, onChange }: { kind: Asset["kind"]; value: string; onChange: (v: string) => void }) {
  const { boot, setBoot, toast } = useStore();
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const items = boot.library.filter((a) => a.kind === kind);
  const add = async (f?: File) => {
    if (!f) return;
    setBusy(true);
    try {
      const d = new FormData();
      d.append("file", f);
      const x = await upload<{ id: string; library: Asset[] }>("/api/library", d, () => {});
      setBoot((b) => ({ ...b, library: x.library }));
      onChange(x.id);
    } catch (e) { toast((e as Error).message, true); }
    setBusy(false);
  };
  return (
    <div className="assets">
      <Pick label={kind === "music" ? "Muzică de fundal" : "Logo"} value={items.some((a) => a.id === value) ? value : ""} onChange={onChange}
        options={[{ v: "", t: kind === "music" ? "Fără muzică" : "Fără logo" }, ...items.map((a) => ({ v: a.id, t: a.name }))]} />
      <button type="button" className="btn" disabled={busy} onClick={() => file.current!.click()}><Icon n="up" />{busy ? "Încarc" : "Încarcă"}</button>
      {value && items.some((a) => a.id === value) && <button type="button" className="btn icon-only quiet" aria-label="Șterge din bibliotecă" title="Șterge din bibliotecă"
        onClick={async () => { try { const x = await del<{ library: Asset[] }>(`/api/library/${value}`); setBoot((b) => ({ ...b, library: x.library })); onChange(""); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" /></button>}
      <input ref={file} type="file" hidden accept={kind === "music" ? "audio/*" : "image/png,image/jpeg,image/webp"} onChange={(e) => { add(e.target.files?.[0]); e.target.value = ""; }} />
    </div>
  );
}

function AudioTab({ r, set }: T) {
  const a = r.audio;
  return (
    <>
      <Group title="Voce">
        <Slider label="Reduce zgomotul de fond" value={a.clean} min={0} max={1} step={0.05} show={(v) => (v ? pct(v) : "oprit")} onChange={(v) => set("audio", { clean: v })} />
        <Slider label="Voce mai clară" value={a.clarity} min={0} max={1} step={0.05} show={(v) => (v ? pct(v) : "oprit")} onChange={(v) => set("audio", { clarity: v })} />
        <small className="hint">Se aud după randare. Pentru o înregistrare cu ecou sau ventilator, începe de la 40%.</small>
        <Toggle label="Volum uniform" hint="Măsoară fiecare clip și îl aduce la același nivel." value={a.normalize} onChange={(v) => set("audio", { normalize: v })} />
        {a.normalize && <Seg label="Nivel" value={a.loudness} onChange={(v) => set("audio", { loudness: v })} options={[{ v: -11, t: "Tare", tip: "-11 LUFS" }, { v: -14, t: "Rețele sociale", tip: "-14 LUFS" }, { v: -16, t: "Podcast", tip: "-16 LUFS" }, { v: -23, t: "TV", tip: "-23 LUFS" }]} />}
      </Group>
      <Group title="Muzică">
      <AssetPick kind="music" value={a.music} onChange={(v) => set("audio", { music: v })} />
      {a.music && <>
        <Slider label="Volumul muzicii" value={a.music_volume} min={0} max={1} step={0.01} show={pct} onChange={(v) => set("audio", { music_volume: v })} />
        <Toggle label="Muzica scade când se vorbește" value={a.duck} onChange={(v) => set("audio", { duck: v })} />
      </>}
      </Group>
      <Seg label="Înjurături" value={a.censor} onChange={(v) => set("audio", { censor: v })} options={[{ v: "off", t: "Lasă-le" }, { v: "mute", t: "Fără sunet" }, { v: "beep", t: "Bip" }]} />
    </>
  );
}

function BrandTab({ r, set }: T) {
  const b = r.brand;
  return (
    <>
      <Text label="Contul tău, pe video" value={b.handle} placeholder="@numele_tau" onChange={(v) => set("brand", { handle: v })} />
      <AssetPick kind="image" value={b.logo} onChange={(v) => set("brand", { logo: v })} />
      {b.logo && <>
        <Seg label="Colț" value={b.logo_pos} onChange={(v) => set("brand", { logo_pos: v })} options={[{ v: "tl", t: "Stânga sus" }, { v: "tr", t: "Dreapta sus" }, { v: "bl", t: "Stânga jos" }, { v: "br", t: "Dreapta jos" }]} />
        <div className="row-fields">
          <Slider label="Mărime" value={b.logo_size} min={0.04} max={0.6} step={0.01} show={pct} onChange={(v) => set("brand", { logo_size: v })} />
          <Slider label="Opacitate" value={b.logo_opacity} min={0.1} max={1} step={0.05} show={pct} onChange={(v) => set("brand", { logo_opacity: v })} />
        </div>
      </>}
      <Toggle label="Bară de progres" value={b.progress} onChange={(v) => set("brand", { progress: v })} />
      {b.progress && <ColorField label="Culoarea barei" value={b.progress_color} onChange={(v) => set("brand", { progress_color: v })} />}
      <Text label="Marcaj de reclamă" value={b.disclosure} placeholder="#ad" onChange={(v) => set("brand", { disclosure: v })}
        hint="Apare în primele 10 secunde și la începutul descrierii. Campaniile plătite îl cer de obicei." />
    </>
  );
}
