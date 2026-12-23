import { useRef, useState } from "react";
import { clock, del, parseClock, upload } from "./api";
import type { Asset, Recipe, Section } from "./types";
import { ColorField, Icon, Pick, Seg, SIGNALS, Slider, Text, Toggle, useStore } from "./ui";

export type Change = <S extends Section>(s: S, v: Partial<Recipe[S]>) => void;
type Tab = { id: Section; name: string };
const TABS: Tab[] = [
  { id: "find", name: "Căutare" }, { id: "frame", name: "Cadru" }, { id: "captions", name: "Subtitrări" }, { id: "hook", name: "Titlu" },
  { id: "cuts", name: "Tăieturi" }, { id: "audio", name: "Sunet" }, { id: "brand", name: "Marcă" },
];
const pct = (v: number) => `${Math.round(v * 100)}%`;
const sec = (v: number) => (v >= 60 ? `${Math.floor(v / 60)} min${v % 60 ? ` ${Math.round(v % 60)} s` : ""}` : `${v} s`);

export const LOOKS: { name: string; v: Partial<Recipe["captions"]> }[] = [
  { name: "Evidențiat", v: { animation: "highlight", font: "Montserrat ExtraBold", size: 3.9, color: "#FFFFFF", accent: "#FFD23F", outline: "#000000", outline_width: 6, uppercase: true, max_words: 4, pop: true } },
  { name: "Casetă", v: { animation: "box", font: "Poppins ExtraBold", size: 3.4, color: "#FFFFFF", accent: "#6C5CE7", outline: "#000000", outline_width: 4, uppercase: false, max_words: 5, pop: true } },
  { name: "Un cuvânt", v: { animation: "word", font: "Anton", size: 6.6, color: "#FFFFFF", accent: "#FF5A4E", outline: "#000000", outline_width: 7, uppercase: true, keywords: true, pop: true } },
  { name: "Pe rând", v: { animation: "reveal", font: "Archivo Black", size: 3.6, color: "#FFFFFF", accent: "#35CDB0", outline: "#101418", outline_width: 5, uppercase: false, keywords: true, max_words: 6, pop: false } },
  { name: "Benzi desenate", v: { animation: "highlight", font: "Bangers", size: 5, color: "#FFFFFF", accent: "#3DF2A0", outline: "#1B1030", outline_width: 8, uppercase: true, max_words: 4, pop: true } },
  { name: "Discret", v: { animation: "plain", font: "Inter", size: 2.7, color: "#FFFFFF", accent: "#FFFFFF", outline: "#000000", outline_width: 3, uppercase: false, punctuation: true, max_words: 8, pop: false } },
];

export function RecipeEditor({ r, set, skipFind, initial }: { r: Recipe; set: Change; skipFind?: boolean; initial?: Section }) {
  const tabs = skipFind ? TABS.slice(1) : TABS;
  const [tab, setTab] = useState<Section>(initial ?? tabs[0].id);
  return (
    <div className="recipe">
      <div className="tabs" role="tablist">
        {tabs.map((t) => <button type="button" key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}>{t.name}</button>)}
      </div>
      <div className="panel" role="tabpanel">
        {tab === "find" && <FindTab r={r} set={set} />}
        {tab === "frame" && <FrameTab r={r} set={set} />}
        {tab === "captions" && <CaptionsTab r={r} set={set} />}
        {tab === "hook" && <HookTab r={r} set={set} />}
        {tab === "cuts" && <CutsTab r={r} set={set} />}
        {tab === "audio" && <AudioTab r={r} set={set} />}
        {tab === "brand" && <BrandTab r={r} set={set} />}
      </div>
    </div>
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

function FindTab({ r, set }: T) {
  const f = r.find;
  const { boot } = useStore();
  return (
    <>
      <CountAndLength r={r} set={set} />
      <Pick label="Tip de conținut" value={f.genre} onChange={(v) => set("find", { genre: v })} options={[
        { v: "auto", t: "Detectează singur" }, { v: "talk", t: "Podcast, interviu" }, { v: "tutorial", t: "Tutorial, educațional" }, { v: "story", t: "Povești, vlog" },
        { v: "comedy", t: "Comedie" }, { v: "gaming", t: "Gaming, stream" }, { v: "sport", t: "Sport" }]} />
      <Text label="Caută ceva anume" value={f.query} onChange={(v) => set("find", { query: v })} placeholder="bani, investiții, greșeli la început"
        hint={boot.ai ? "Descrie în cuvintele tale ce momente vrei." : "Cuvinte sau subiecte. Cu AI pornit în Setări poți scrie și descrieri libere."} />
      <fieldset>
        <legend>Ce contează la alegere</legend>
        {SIGNALS.map((s) => <Slider key={s.id} label={s.name} color={`var(--${s.id})`} value={f.weights[s.id]} min={0} max={2} step={0.25}
          show={(v) => (v === 0 ? "ignorat" : v < 1 ? "mai puțin" : v === 1 ? "normal" : v < 2 ? "mai mult" : "dublu")}
          onChange={(v) => set("find", { weights: { ...f.weights, [s.id]: v } })} />)}
      </fieldset>
      <div className="row-fields">
        <Slider label="Varietate" value={f.spread} min={0} max={1} step={0.1} show={pct} onChange={(v) => set("find", { spread: v })} />
        <Slider label="Scor minim" value={f.min_score} min={0} max={90} step={5} show={(v) => (v ? String(v) : "oricât")} onChange={(v) => set("find", { min_score: v })} />
      </div>
      <Pick label="Limba vorbită" value={f.language} onChange={(v) => set("find", { language: v })} options={[
        { v: "auto", t: "Detectează singur" }, { v: "ro", t: "Română" }, { v: "en", t: "Engleză" }, { v: "es", t: "Spaniolă" }, { v: "it", t: "Italiană" }, { v: "fr", t: "Franceză" },
        { v: "de", t: "Germană" }, { v: "pt", t: "Portugheză" }, { v: "hu", t: "Maghiară" }, { v: "ru", t: "Rusă" }, { v: "uk", t: "Ucraineană" }, { v: "tr", t: "Turcă" }, { v: "pl", t: "Poloneză" }]} />
      <Span r={r} set={set} />
      {boot.ai && <Toggle label="Folosește AI" hint="Modelul citește transcrierea și alege după sens. Restul semnalelor rămân în calcul." value={f.use_llm} onChange={(v) => set("find", { use_llm: v })} />}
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
      <div className="row-fields">
        <Seg label="Rezoluție" value={f.height} onChange={(v) => set("frame", { height: v })} options={[{ v: 1080, t: "1080p" }, { v: 720, t: "720p", tip: "De două ori mai rapid" }]} />
        <Seg label="Cadre pe secundă" value={f.fps} onChange={(v) => set("frame", { fps: v })} options={[{ v: 0, t: "Ca sursa" }, { v: 24, t: "24" }, { v: 30, t: "30" }, { v: 60, t: "60" }]} />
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
              <button type="button" key={l.name} className="look" aria-pressed={l.v.font === c.font && l.v.animation === c.animation && l.v.accent === c.accent} onClick={() => set("captions", { keywords: false, punctuation: false, ...l.v })}>
                <span style={{ fontFamily: `"${l.v.font}"`, textTransform: l.v.uppercase ? "uppercase" : "none", fontSize: l.v.animation === "word" ? 22 : l.v.animation === "plain" ? 13 : 16 }}>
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
        {c.animation !== "word" && <Slider label="Cuvinte pe ecran" value={c.max_words} min={1} max={12} onChange={(v) => set("captions", { max_words: v })} />}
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
      <Toggle label="Scoate bâlbele" hint="„ăă”, „îî”, „um”, „uh”" value={c.remove_fillers} onChange={(v) => set("cuts", { remove_fillers: v })} />
      <Slider label="Viteză" value={c.speed} min={0.5} max={2} step={0.05} show={(v) => `${v.toFixed(2)}×`} onChange={(v) => set("cuts", { speed: v })} />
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
      <Toggle label="Volum uniform" hint="Același nivel la toate clipurile, potrivit pentru rețelele sociale (-14 LUFS)." value={a.normalize} onChange={(v) => set("audio", { normalize: v })} />
      <AssetPick kind="music" value={a.music} onChange={(v) => set("audio", { music: v })} />
      {a.music && <>
        <Slider label="Volumul muzicii" value={a.music_volume} min={0} max={1} step={0.01} show={pct} onChange={(v) => set("audio", { music_volume: v })} />
        <Toggle label="Muzica scade când se vorbește" value={a.duck} onChange={(v) => set("audio", { duck: v })} />
      </>}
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
