import { CameraMark, type Film } from "./camera";
import { Fragment, useId, useRef, useState } from "react";
import { clock, del, parseClock, upload } from "./api";
import type { Asset, Font, Recipe, Section, Titled } from "./types";
import { lookMatrix } from "./effects";
import { findOptions } from "./options";
import { Person } from "./preview";
import { ColorField, Danger, Group, Icon, Pick, Sections, Seg, SIGNALS, Slider, Text, Toggle, loadFont, useStore } from "./ui";

export type Change = <S extends Section>(s: S, v: Partial<Recipe[S]>) => void;
type Tab = "pick" | "algo" | "frame" | "look" | "captions" | "hook" | "end" | "cuts" | "moves" | "audio" | "brand" | "export";
const TABS: { id: Tab; name: string; icon: string; of: Section }[] = [
  { id: "pick", name: "Clips", icon: "count", of: "find" }, { id: "algo", name: "Algorithm", icon: "target", of: "find" }, { id: "frame", name: "Frame", icon: "frame", of: "frame" },
  { id: "look", name: "Color", icon: "drop", of: "look" }, { id: "captions", name: "Subtitles", icon: "text", of: "captions" }, { id: "hook", name: "Title", icon: "title", of: "hook" },
  { id: "end", name: "Ending", icon: "flag", of: "end" }, { id: "cuts", name: "Cuts", icon: "cut", of: "cuts" }, { id: "moves", name: "Transitions", icon: "swap", of: "cuts" }, { id: "audio", name: "Sound", icon: "sound", of: "audio" }, { id: "brand", name: "Brand", icon: "badge", of: "brand" },
  { id: "export", name: "Export", icon: "box", of: "export" },
];
const PICK_KEYS = ["count_mode", "count", "min_len", "max_len", "prefer", "range_start", "range_end", "skip_start", "skip_end", "min_score", "spread"];
const MOVE_KEYS = ["transition", "transition_gap", "fade_in", "fade_out"];
/** Two tabs may show halves of the same section. */
const inTab = (t: { id: Tab; of: Section }, k: string) => (t.of === "find" ? PICK_KEYS.includes(k) === (t.id === "pick") : t.of === "cuts" ? MOVE_KEYS.includes(k) === (t.id === "moves") : true);
const pct = (v: number) => `${Math.round(v * 100)}%`;
const sec = (v: number) => (v >= 60 ? `${Math.floor(v / 60)} min${v % 60 ? ` ${Math.round(v % 60)} s` : ""}` : `${v} s`);

export const LOOKS: { name: string; v: Partial<Recipe["captions"]> }[] = [
  { name: "Highlight", v: { animation: "highlight", font: "Montserrat ExtraBold", size: 3.9, color: "#FFFFFF", accent: "#FFD23F", outline: "#000000", outline_width: 6, uppercase: true, max_words: 4, pop: true } },
  { name: "Box", v: { animation: "box", font: "Poppins ExtraBold", size: 3.4, color: "#FFFFFF", accent: "#6C5CE7", outline: "#000000", outline_width: 4, uppercase: false, max_words: 5, pop: true } },
  { name: "One word", v: { animation: "word", font: "Anton", size: 6.6, color: "#FFFFFF", accent: "#FF5A4E", outline: "#000000", outline_width: 7, uppercase: true, keywords: true, pop: true } },
  { name: "Build-up", v: { animation: "reveal", font: "Archivo Black", size: 3.6, color: "#FFFFFF", accent: "#35CDB0", outline: "#101418", outline_width: 5, uppercase: false, keywords: true, max_words: 6, pop: false } },
  { name: "Comic", v: { animation: "highlight", font: "Bangers", size: 5, color: "#FFFFFF", accent: "#3DF2A0", outline: "#1B1030", outline_width: 8, uppercase: true, max_words: 4, pop: true } },
  { name: "Subtle", v: { animation: "plain", font: "Inter", size: 2.7, color: "#FFFFFF", accent: "#FFFFFF", outline: "#000000", outline_width: 3, uppercase: false, punctuation: true, max_words: 8, pop: false } },
  { name: "Poster", v: { animation: "highlight", font: "Bebas Neue", size: 5.6, color: "#FFFFFF", accent: "#FF9D4D", outline: "#101418", outline_width: 5, uppercase: true, max_words: 4, spacing: 2, pop: true } },
  { name: "Cinema", v: { animation: "plain", font: "Oswald", size: 3.4, color: "#FFF6E4", accent: "#FFF6E4", outline: "#000000", outline_width: 2, uppercase: true, max_words: 6, spacing: 4, lines: 1, pop: false } },
  { name: "Playful", v: { animation: "box", font: "Baloo 2 ExtraBold", size: 4.2, color: "#FFFFFF", accent: "#E8437A", outline: "#3A0F22", outline_width: 5, uppercase: false, max_words: 4, pop: true } },
  { name: "Karaoke", v: { animation: "karaoke", font: "Bricolage Grotesque ExtraBold", size: 4, color: "#FFFFFF", accent: "#FFD23F", outline: "#000000", outline_width: 4, uppercase: false, max_words: 5, pop: true, entrance: "fade" } },
  { name: "Neon", v: { animation: "glow", font: "Unbounded ExtraBold", size: 3, color: "#FFFFFF", accent: "#B26BFF", outline: "#12061F", outline_width: 3, uppercase: true, max_words: 3, pop: true, entrance: "blur" } },
  { name: "Panel", v: { animation: "highlight", font: "Space Grotesk", size: 3.3, color: "#FFFFFF", accent: "#7FE7FF", outline: "#000000", outline_width: 0, uppercase: false, max_words: 6, pop: true, entrance: "rise", plate: true, plate_color: "#0B1216", plate_opacity: 0.8 } },
  { name: "Spotlight", v: { animation: "underline", font: "Montserrat ExtraBold", size: 3.7, color: "#FFFFFF", accent: "#3DF2A0", outline: "#000000", outline_width: 5, uppercase: true, max_words: 5, pop: false, dim: 0.55 } },
  { name: "Tilted", v: { animation: "highlight", font: "Anton", size: 5.2, color: "#FFFFFF", accent: "#FF5A4E", outline: "#000000", outline_width: 7, uppercase: true, max_words: 3, pop: true, angle: -5 } },
  { name: "Handwritten", v: { animation: "reveal", font: "Caveat", size: 5.6, color: "#FFF6E4", accent: "#FFD23F", outline: "#2A1B10", outline_width: 3, uppercase: false, max_words: 6, pop: true, entrance: "fade" } },
  { name: "Magazine", v: { animation: "plain", font: "Playfair Display ExtraBold", size: 3.8, color: "#FFFFFF", accent: "#E9C46A", outline: "#000000", outline_width: 1, shadow: 3, uppercase: false, max_words: 6, keywords: true, pop: true, entrance: "fade" } },
  { name: "News", v: { animation: "reveal", font: "Barlow Condensed ExtraBold", size: 4.6, color: "#FFFFFF", accent: "#6DB5FF", outline: "#0A1A2A", outline_width: 5, uppercase: true, max_words: 6, lines: 2, pop: false } },
];
/** What a style sets back when it says nothing about it. */
const PLAIN = { keywords: false, punctuation: false, spacing: 0, lines: 2, shadow: 0, entrance: "pop", align: "center", angle: 0, dim: 0, plate: false } as const;

type LookV = Partial<Recipe["look"]>;
const NATURAL = { brightness: 0, contrast: 1, saturation: 1, warmth: 0, tint: 0, fade: 0, sharpen: 0, vignette: 0, grain: 0 };
export const COLORS: { name: string; v: LookV }[] = [
  { name: "Natural", v: {} },
  { name: "Vivid", v: { brightness: 0.01, contrast: 1.08, saturation: 1.3, sharpen: 0.25 } },
  { name: "Cinema", v: { brightness: -0.02, contrast: 1.18, saturation: 0.86, warmth: 0.2, vignette: 0.35 } },
  { name: "Film", v: { contrast: 1.04, saturation: 0.9, warmth: 0.25, fade: 0.5, grain: 0.45, vignette: 0.2 } },
  { name: "Warm", v: { brightness: 0.02, contrast: 1.02, saturation: 1.1, warmth: 0.55 } },
  { name: "Cool", v: { contrast: 1.06, saturation: 0.95, warmth: -0.5 } },
  { name: "Night", v: { brightness: -0.06, contrast: 1.16, saturation: 0.8, warmth: -0.65, tint: 0.15, vignette: 0.55 } },
  { name: "Rose", v: { brightness: 0.03, saturation: 1.04, warmth: 0.2, tint: 0.45, fade: 0.25 } },
  { name: "Bright", v: { brightness: 0.07, contrast: 1.04, saturation: 1.06, warmth: 0.05 } },
  { name: "Black and white", v: { contrast: 1.15, saturation: 0, sharpen: 0.15 } },
  { name: "Old reel", v: { contrast: 1.1, saturation: 0, fade: 0.55, grain: 0.7, vignette: 0.6 } },
].map((x) => ({ ...x, v: { ...NATURAL, ...x.v } }));
const sameLook = (a: LookV, b: Recipe["look"]) => (Object.keys(a) as (keyof typeof NATURAL)[]).every((k) => Math.abs(a[k]! - b[k]) < 1e-6);

const LAYOUTS: Record<string, string> = { auto: "automatic", follow: "follows the speaker", split: "two speakers", stack: "camera and screen", fit: "full picture", center: "centered", manual: "set by hand" };
const GENRE: Record<string, string> = { auto: "Detect automatically", talk: "Podcast, interview", tutorial: "Tutorial, educational", story: "Stories, vlog", comedy: "Comedy", gaming: "Gaming, little talk", stream: "Live stream", sport: "Sports" };
const MOVES: Record<string, string> = { none: "", flash: "Flash", zoom: "Zoom in", shake: "Shake", blur: "Blur", dip: "Dip to black" };
const CODEC: Record<string, string> = { h264: "H.264", hevc: "HEVC", av1: "AV1" };

/** One line about each section, so the whole recipe is visible without opening anything. */
function note(t: Tab, r: Recipe): string {
  const f = r.find, a = r.audio, b = r.brand, c = r.cuts;
  switch (t) {
    case "pick": return `${f.count_mode === "fixed" ? `${f.count} clips` : "Automatic"}, ${short(f.min_len)}–${short(f.max_len)}`;
    case "algo": return f.query.trim() ? `Looks for: ${f.query.trim()}` : GENRE[f.genre];
    case "frame": return `${r.frame.aspect}, ${LAYOUTS[r.frame.layout]}`;
    case "look": return [COLORS.find((x) => sameLook(x.v, r.look))?.name ?? "Custom", r.look.auto && "corrected", r.look.lut && "LUT"].filter(Boolean).join(", ");
    case "captions": return r.captions.enabled ? r.captions.font.replace(" ExtraBold", "") : "No text";
    case "hook": return !r.hook.enabled ? "Off" : r.hook.seconds ? `First ${r.hook.seconds} s` : "Whole clip";
    case "end": return r.end.enabled ? r.end.text : "Off";
    case "moves": return [MOVES[c.transition], c.fade_in > 0 && "fade in", c.fade_out > 0 && "fade out"].filter(Boolean).join(", ") || "Straight cuts";
    case "cuts": return [c.remove_silence && "no pauses", c.remove_fillers && "no filler words", c.speed !== 1 && `${c.speed.toFixed(2)}×`].filter(Boolean).join(", ") || "Nothing cut";
    case "audio": return [a.normalize ? `${a.loudness} LUFS` : "original volume", a.clean > 0 && (a.cleaner === "studio" ? "studio voice" : "cleaned up"), a.music && "music", a.sfx !== "none" && "effects"].filter(Boolean).join(", ");
    case "brand": return [b.handle.trim(), b.logo && "logo", b.intro && "intro", b.outro && "ending", b.wave && "sound wave", b.progress && "bar", b.disclosure.trim()].filter(Boolean).join(", ") || "Nothing added";
    case "export": return `${CODEC[r.export.codec]}, ${r.frame.height}p${r.export.also.length ? `, ${r.export.also.length + 1} formats` : ""}`;
  }
}
const short = (v: number) => (v >= 60 && v % 60 === 0 ? `${v / 60} min` : `${v} s`);

/** Types a few letters, picks an option, and the editor opens at it. */
function OptionFinder({ tabs, go }: { tabs: { id: Tab; name: string }[]; go: (tab: Tab, name: string) => void }) {
  const [q, setQ] = useState(""), [at, setAt] = useState(0), id = useId();
  const found = findOptions(q, tabs), k = Math.min(at, found.length - 1);
  const pick = (i: number) => { const x = found[i]; if (!x) return; setQ(""); go(x.tab as Tab, x.name); };
  return (
    <div className="opt-find" onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setQ("")}>
      <Icon n="search" />
      <input type="text" role="combobox" aria-expanded={q.trim() !== ""} aria-controls={id} aria-activedescendant={found[k] ? `${id}-${k}` : undefined} aria-label="Find an option" placeholder="Find an option" value={q}
        onChange={(e) => { setQ(e.target.value); setAt(0); }} onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setAt((k + (e.key === "ArrowDown" ? 1 : -1) + found.length) % Math.max(1, found.length)); }
          else if (e.key === "Enter") { e.preventDefault(); pick(k); }
          else if (e.key === "Escape" && q) { e.stopPropagation(); setQ(""); }
        }} />
      {q.trim() && <ul id={id} role="listbox" aria-label="Options">
        {found.map((x, i) => <li key={x.tab + x.name} id={`${id}-${i}`} role="option" aria-selected={i === k} onMouseDown={(e) => e.preventDefault()} onClick={() => pick(i)}>{x.name}<small>{x.of}</small></li>)}
        {!found.length && <li className="dim" role="presentation">No option with this name</li>}
      </ul>}
    </div>
  );
}

/** Brings an option into view and marks it for a moment. */
function point(box: HTMLElement | null, name: string) {
  const all = [...(box?.querySelectorAll<HTMLElement>(".panel .label, .panel h3, .panel label, .panel legend, .panel b") ?? [])];
  const el = all.find((x) => x.textContent?.trim() === name) ?? all.find((x) => x.textContent?.trim().startsWith(name));
  const whole = el?.closest<HTMLElement>(".field, .toggle, .group") ?? el;
  if (!whole) return;
  document.querySelectorAll(".pointed").forEach((x) => x.classList.remove("pointed"));
  whole.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  whole.querySelector<HTMLElement>("input, select, textarea, button")?.focus({ preventScroll: true });
  whole.classList.add("pointed");
  setTimeout(() => whole.classList.remove("pointed"), 1800);
}

export function RecipeEditor({ r, set, skipFind, initial, film, again }: { again?: number; r: Recipe; set: Change; skipFind?: boolean; initial?: Section; film?: Film }) {
  const { boot } = useStore();
  const tabs = skipFind ? TABS.filter((t) => t.of !== "find") : TABS;
  const [tab, setTab] = useState<Tab>((initial as Tab) ?? tabs[0].id);
  const [round, setRound] = useState(0);
  const now = TABS.find((t) => t.id === tab)!;
  // the fields of this section that differ from the defaults
  const diff = (t: (typeof TABS)[number]) => {
    const base = boot.defaults[t.of] as Record<string, unknown>, mine = r[t.of] as Record<string, unknown>;
    return Object.fromEntries(Object.keys(base).filter((k) => inTab(t, k) && JSON.stringify(base[k]) !== JSON.stringify(mine[k])).map((k) => [k, base[k]]));
  };
  const back = diff(now);
  const box = useRef<HTMLDivElement>(null);
  return (<div className="recipe-editor" ref={box}>
    <OptionFinder tabs={tabs} go={(t, name) => { setTab(t); setTimeout(() => point(box.current, name), 60); }} />
    <Sections label="Recipe" at={tab} go={setTab} items={tabs.map((t) => ({ id: t.id, name: t.name, icon: t.icon, note: note(t.id, r), changed: Object.keys(diff(t)).length > 0 }))}>
      <div className="panel-head"><h2>{now.name}</h2>
        {Object.keys(back).length > 0 && <button type="button" className="btn quiet" onClick={() => { set(now.of, structuredClone(back)); setRound(round + 1); }}><Icon n="undo" />Defaults</button>}</div>
      <Fragment key={`${round} ${again}`}>
        {tab === "pick" && <PickTab r={r} set={set} />}
        {tab === "algo" && <AlgoTab r={r} set={set} />}
        {tab === "frame" && <FrameTab r={r} set={set} film={film} />}
        {tab === "look" && <LookTab r={r} set={set} />}
        {tab === "captions" && <CaptionsTab r={r} set={set} />}
        {tab === "hook" && <HookTab r={r} set={set} />}
        {tab === "end" && <EndTab r={r} set={set} />}
        {tab === "moves" && <MovesTab r={r} set={set} />}
        {tab === "cuts" && <CutsTab r={r} set={set} />}
        {tab === "audio" && <AudioTab r={r} set={set} />}
        {tab === "brand" && <BrandTab r={r} set={set} />}
        {tab === "export" && <ExportTab r={r} set={set} />}
      </Fragment>
    </Sections>
  </div>
  );
}
type T = { r: Recipe; set: Change };

const LENGTHS = [{ t: "Short", a: 10, b: 25 }, { t: "Standard", a: 20, b: 60 }, { t: "Over a minute", a: 61, b: 120 }, { t: "Long", a: 120, b: 420 }];

export function CountAndLength({ r, set }: T) {
  const f = r.find;
  return (
    <>
      <div className="row-fields">
        <Seg label="How many clips" value={f.count_mode} onChange={(v) => set("find", { count_mode: v })}
          options={[{ v: "auto", t: "Automatic", tip: "As many as deserve it: stops when the remaining moments are clearly weaker" }, { v: "fixed", t: "Fixed number" }]} />
        {f.count_mode === "fixed" && <Slider label="Number" value={f.count} min={1} max={30} onChange={(v) => set("find", { count: v })} />}
      </div>
      <Seg label="Clip length" value={LENGTHS.find((l) => l.a === f.min_len && l.b === f.max_len)?.t ?? ""} onChange={(v) => { const l = LENGTHS.find((x) => x.t === v)!; set("find", { min_len: l.a, max_len: l.b }); }}
        options={LENGTHS.map((l) => ({ v: l.t, t: l.t, tip: `${sec(l.a)} – ${sec(l.b)}` }))} />
      <div className="row-fields">
        <Slider label="Minimum" value={f.min_len} min={5} max={300} step={f.min_len >= 60 ? 5 : 1} show={sec} onChange={(v) => set("find", { min_len: v, max_len: Math.max(f.max_len, v + 5) })} />
        <Slider label="Maximum" value={f.max_len} min={10} max={600} step={f.max_len >= 60 ? 5 : 1} show={sec} onChange={(v) => set("find", { max_len: v, min_len: Math.min(f.min_len, Math.max(5, v - 5)) })} />
      </div>
    </>
  );
}

function PickTab({ r, set }: T) {
  const f = r.find;
  return (
    <>
      <Group><CountAndLength r={r} set={set} />
        <Seg label="Preferred length" value={f.prefer} onChange={(v) => set("find", { prefer: v })} options={[
          { v: "short", t: "Shorter", tip: "Leans towards the minimum" }, { v: "auto", t: "Whatever works best", tip: "Slightly prefers 22–50 seconds" }, { v: "long", t: "Longer", tip: "Leans towards the maximum" }]} />
      </Group>
      <Group title="How strict">
        <div className="row-fields">
          <Slider label="Minimum score" value={f.min_score} min={0} max={90} step={5} show={(v) => (v ? String(v) : "any")} onChange={(v) => set("find", { min_score: v })} />
          <Slider label="Variety" value={f.spread} min={0} max={1} step={0.1} show={pct} onChange={(v) => set("find", { spread: v })} />
        </div>
      </Group>
      <Group title="Which part of the video">
        <div className="row-fields">
          <Slider label="Skip the intro" value={f.skip_start} min={0} max={600} step={5} show={(v) => (v ? sec(v) : "no")} onChange={(v) => set("find", { skip_start: v })} />
          <Slider label="Skip the ending" value={f.skip_end} min={0} max={600} step={5} show={(v) => (v ? sec(v) : "no")} onChange={(v) => set("find", { skip_end: v })} />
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
        <Pick label="Content type" value={f.genre} onChange={(v) => set("find", { genre: v })} options={Object.entries(GENRE).map(([v, t]) => ({ v, t }))} />
        <Text label="Look for something specific" value={f.query} onChange={(v) => set("find", { query: v })} placeholder="money, investing, beginner mistakes"
          hint={boot.ai ? "Describe the moments you want in your own words." : "Words or topics. With AI turned on in Settings you can also write free descriptions."} />
        <Text label="Avoid" value={f.avoid} onChange={(v) => set("find", { avoid: v })} placeholder="politics, a guest's name" hint="Ads and calls to subscribe are avoided anyway." />
      </Group>
      <Group title="What matters when choosing">
        {SIGNALS.map((s) => <div className="signal" key={s.id}><Slider label={s.name} color={`var(--${s.id})`} value={f.weights[s.id]} min={0} max={2} step={0.25}
          show={(v) => (v === 0 ? "ignored" : v < 1 ? "less" : v === 1 ? "normal" : v < 2 ? "more" : "double")}
          onChange={(v) => set("find", { weights: { ...f.weights, [s.id]: v } })} /><small className="hint">{s.tip}</small></div>)}
      </Group>
      <Group title="Transcription">
        <Pick label="Spoken language" value={f.language} onChange={(v) => set("find", { language: v })} options={[
          { v: "en", t: "English" }, { v: "detect", t: "Detect automatically" }, { v: "es", t: "Spanish" }, { v: "it", t: "Italian" }, { v: "fr", t: "French" },
          { v: "de", t: "German" }, { v: "pt", t: "Portuguese" }, { v: "ro", t: "Romanian" }, { v: "hu", t: "Hungarian" }, { v: "ru", t: "Russian" }, { v: "uk", t: "Ukrainian" }, { v: "tr", t: "Turkish" }, { v: "pl", t: "Polish" }, { v: "ar", t: "Arabic" }]}
          hint={f.language === "detect" ? "Clipper listens to several parts of the video and recognizes the language." : "For videos in other languages, choose the language or Detect automatically."} />
        {boot.ai && <Toggle label="Use AI" hint="The model reads the transcript and chooses by meaning. The other signals still count." value={f.use_llm} onChange={(v) => set("find", { use_llm: v })} />}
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
        <Text label="Search from" value={a} placeholder="0:00" onChange={(v) => { setA(v); const t = parseClock(v); if (!v.trim() || t !== null) set("find", { range_start: t ?? 0 }); }} />
        <Text label="to" value={b} placeholder="end" onChange={(v) => { setB(v); const t = parseClock(v); if (!v.trim() || t !== null) set("find", { range_end: t ?? 0 }); }} />
      </div>
      {(wrong(a) || wrong(b)) && <small className="hint warn">Write the time as 1:30 or 1:02:03.</small>}
    </>
  );
}

function LookTab({ r, set }: T) {
  const k = r.look;
  const off = (v: number) => (v ? pct(v) : "none");
  const signed = (v: number) => (v ? `${v > 0 ? "+" : ""}${Math.round(v * 100)}` : "0");
  return (
    <>
      <div className="swatches">
        {COLORS.map((c) => <button type="button" key={c.name} aria-pressed={sameLook(c.v, k)} onClick={() => set("look", c.v)}>
          <span><Person id={`c-${c.name.replaceAll(" ", "-")}`} matrix={lookMatrix(c.v)} /></span>{c.name}</button>)}
      </div>
      <Toggle label="Correct each clip automatically" hint="Measures the exposure, the contrast and the white balance of the footage and fixes what is off. Your settings are applied on top." value={k.auto} onChange={(v) => set("look", { auto: v })} />
      <Group title="Adjustments">
        <div className="row-fields">
          <Slider label="Brightness" value={k.brightness} zero={0} min={-0.3} max={0.3} step={0.01} show={signed} onChange={(v) => set("look", { brightness: v })} />
          <Slider label="Contrast" value={k.contrast} zero={1} min={0.5} max={1.6} step={0.02} show={(v) => signed(v - 1)} onChange={(v) => set("look", { contrast: v })} />
          <Slider label="Saturation" value={k.saturation} zero={1} min={0} max={2} step={0.02} show={(v) => (v ? signed(v - 1) : "black and white")} onChange={(v) => set("look", { saturation: v })} />
          <Slider label="Temperature" value={k.warmth} zero={0} min={-1} max={1} step={0.05} show={(v) => (v ? `${signed(v)} ${v > 0 ? "warm" : "cool"}` : "neutral")} onChange={(v) => set("look", { warmth: v })} />
          <Slider label="Tint" value={k.tint} zero={0} min={-1} max={1} step={0.05} show={(v) => (v ? `${signed(v)} ${v > 0 ? "magenta" : "green"}` : "neutral")} onChange={(v) => set("look", { tint: v })} />
          <Slider label="Faded blacks" value={k.fade} min={0} max={1} step={0.05} show={off} onChange={(v) => set("look", { fade: v })} />
          <Slider label="Dark corners" value={k.vignette} min={0} max={1} step={0.05} show={off} onChange={(v) => set("look", { vignette: v })} />
          <Slider label="Film grain" value={k.grain} min={0} max={1} step={0.05} show={off} onChange={(v) => set("look", { grain: v })} />
        </div>
        <Slider label="Sharpness" value={k.sharpen} min={0} max={1} step={0.05} show={(v) => (v ? pct(v) : "none")} onChange={(v) => set("look", { sharpen: v })} />
        <small className="hint">The colors of the text and logo do not change. Sharpness only shows after rendering. Double-click a slider to reset it.</small>
      </Group>
      <Group title="LUT">
        <AssetPick kind="lut" value={k.lut} onChange={(v) => set("look", { lut: v })} />
        {k.lut ? <Slider label="LUT strength" value={k.lut_strength} min={0} max={1} step={0.05} show={pct} onChange={(v) => set("look", { lut_strength: v })} />
          : null}
        <small className="hint">{k.lut ? "Shown on your clips in the editor and after rendering, not on the drawing beside these settings." : "A ready-made color grade in a .cube file, the same kind that Premiere, DaVinci Resolve and CapCut use."}</small>
      </Group>
    </>
  );
}

const NAMES = [["{nr}", "number"], ["{title}", "title"], ["{score}", "score"], ["{source}", "video name"], ["{date}", "date"]];
function ExportTab({ r, set }: T) {
  const x = r.export, f = r.frame;
  const sample: Record<string, string> = { nr: "01", title: "The_mistake_at_the_start", score: "87", source: "Podcast_12", date: "2027-01-15" };
  return (
    <>
      <Group title="Video">
        <Seg label="Resolution" value={f.height} onChange={(v) => set("frame", { height: v })} options={[{ v: 1080, t: "1080p" }, { v: 720, t: "720p", tip: "Twice as fast" }]} />
        <Seg label="Frames per second" value={f.fps} onChange={(v) => set("frame", { fps: v })} options={[{ v: 0, t: "Same as source" }, { v: 24, t: "24" }, { v: 30, t: "30" }, { v: 60, t: "60" }]} />
        <Seg label="Codec" value={x.codec} onChange={(v) => set("export", { codec: v })} options={[{ v: "h264", t: "H.264", tip: "Works everywhere" }, { v: "hevc", t: "HEVC", tip: "Smaller files, slower rendering" }, { v: "av1", t: "AV1", tip: "Smallest files, newer devices" }]} />
        <small className="hint">{x.codec === "h264" ? "Works on every platform and every phone." : x.codec === "hevc" ? "Smaller files, but some browsers cannot play them and rendering takes longer." : "The smallest files. Older phones and some editors cannot open them."}</small>
        <Seg label="Quality" value={x.quality} onChange={(v) => set("export", { quality: v })} options={[{ v: "small", t: "Small file" }, { v: "balanced", t: "Balanced" }, { v: "high", t: "Maximum" }]} />
        <Seg label="Audio, kbps" value={x.audio_kbps} onChange={(v) => set("export", { audio_kbps: v })} options={[128, 160, 192, 256].map((v) => ({ v, t: String(v) }))} />
      </Group>
      <Group title="Other formats">
        <div className="field"><span className="label">Also make every clip in</span><div className="chips">{(["9:16", "4:5", "1:1", "16:9"] as const).filter((a) => a !== f.aspect).map((a) => (
          <button type="button" key={a} className="chip" aria-pressed={x.also.includes(a)} onClick={() => set("export", { also: x.also.includes(a) ? x.also.filter((y) => y !== a) : [...x.also.filter((y) => y !== f.aspect), a] })}>{a}</button>))}</div></div>
        <small className="hint">Each one is framed again for its shape, not cropped from the first. Rendering takes longer accordingly.</small>
        <Toggle label="Cover picture" hint="The sharpest frame of the clip with the title on it, as a JPG." value={x.cover} onChange={(v) => set("export", { cover: v })} />
      </Group>
      <Group title="Files">
        <Text label="File names" value={x.name} onChange={(v) => set("export", { name: v.slice(0, 80) })} placeholder="{nr}_{title}"
          hint={`Example: ${x.name.replace(/\{(\w+)\}/g, (_, k) => sample[k] ?? "").trim().replace(/\s+/g, "_") || "clip"}.mp4`} />
        <div className="chips">{NAMES.map(([k, t]) => <button type="button" key={k} className="chip small" onClick={() => set("export", { name: `${x.name}${x.name && !/[_\-\s]$/.test(x.name) ? "_" : ""}${k}`.slice(0, 80) })}><Icon n="plus" />{t}</button>)}</div>
        <Text label="At the end of every post" multi={3} value={x.footer} onChange={(v) => set("export", { footer: v.slice(0, 500) })} placeholder={"Original: {channel}\n{link}"}
          hint="Added under every description you copy or download. {channel}, {video} and {link} are filled in for you." />
        <Toggle label="Add subtitles to the archive" hint="An SRT file next to every clip, for YouTube and video editors." value={x.srt} onChange={(v) => set("export", { srt: v })} />
        <Toggle label="Add the post text to the archive" hint="Title, description and hashtags, ready to copy." value={x.txt} onChange={(v) => set("export", { txt: v })} />
      </Group>
    </>
  );
}

function FrameTab({ r, set, film }: T & { film?: Film }) {
  const f = r.frame;
  return (
    <>
      <Seg label="Format" value={f.aspect} onChange={(v) => set("frame", { aspect: v })} options={[
        { v: "9:16", t: "9:16", tip: "TikTok, Reels, Shorts" }, { v: "4:5", t: "4:5", tip: "Instagram feed" }, { v: "1:1", t: "1:1" }, { v: "16:9", t: "16:9", tip: "YouTube" }]} />
      <Pick label="Framing" value={f.layout} onChange={(v) => set("frame", { layout: v })} options={[
        { v: "auto", t: "Automatic, scene by scene" }, { v: "follow", t: "Follow the speaker" }, { v: "split", t: "Two speakers, stacked" },
        { v: "stack", t: "Streamer's camera and the screen" }, { v: "fit", t: "Full picture with background" }, { v: "center", t: "Center crop" }, { v: "manual", t: "I pick the point" }]} />
      {f.layout === "manual" && <Slider label="Left-right position" value={f.focus_x} min={0} max={1} step={0.01} show={pct} onChange={(v) => set("frame", { focus_x: v })} />}
      {f.layout === "manual" && f.zoom > 1 && <Slider label="Up-down position" value={f.focus_y} min={0} max={1} step={0.01} show={pct} onChange={(v) => set("frame", { focus_y: v })} />}
      <Slider label="Closeness" value={f.zoom} min={1} max={3} step={0.05} show={(v) => `${v.toFixed(2)}×`} onChange={(v) => set("frame", { zoom: v })} />
      <Toggle label="Crop black bars" hint="Only if they are part of the source video." value={f.trim_bars} onChange={(v) => set("frame", { trim_bars: v })} />
      {f.layout === "auto" && <Seg label="When there is no face" value={f.empty} onChange={(v) => set("frame", { empty: v })} options={[{ v: "blur", t: "Full picture" }, { v: "crop", t: "Crop to the action" }]} />}
      {(f.layout === "auto" || f.layout === "stack") && <Group title="Streams and games" hint="For videos with a small camera over the screen.">
        <Seg label="Camera" value={f.cam_place} onChange={(v) => set("frame", { cam_place: v })} options={[{ v: "top", t: "On top" }, { v: "bottom", t: "At the bottom" }]} />
        <Seg label="Screen" value={f.screen} onChange={(v) => set("frame", { screen: v })} options={[{ v: "fill", t: "Where something happens" }, { v: "whole", t: "All of it, smaller" }]} />
        <div className="row-fields">
          <Slider label="Camera share" value={f.cam_share} min={0.2} max={0.6} step={0.02} show={pct} onChange={(v) => set("frame", { cam_share: v })} />
          {f.layout === "stack" && f.screen === "fill" && <Slider label="Screen, left to right" value={f.focus_x} min={0} max={1} step={0.01} show={(v) => (v === 0.5 ? "automatic" : pct(v))} onChange={(v) => set("frame", { focus_x: v })} />}
        </div>
        <CameraMark film={film} value={f.cam_box} onChange={(v) => set("frame", { cam_box: v })} />
      </Group>}
      <Group title="Camera movement">
        <div className="row-fields">
          <Slider label="Alternate zoom between sentences" value={f.punch} min={0} max={0.4} step={0.02} show={(v) => (v ? `+${Math.round(v * 100)}%` : "off")} onChange={(v) => set("frame", { punch: v })} />
          <Slider label="Slow push in" value={f.drift} min={0} max={0.3} step={0.01} show={(v) => (v ? `+${Math.round(v * 100)}%` : "off")} onChange={(v) => set("frame", { drift: v })} />
        </div>
        {f.punch > 0 && <Seg label="The zoom changes" value={f.punch_style} onChange={(v) => set("frame", { punch_style: v })} options={[{ v: "cut", t: "At once", tip: "Like a cut to a second camera" }, { v: "smooth", t: "Smoothly" }]} />}
      </Group>
      <Group title="Background" hint="Seen when the whole picture is shown in a taller frame.">
        <Seg label="Fill" value={f.background} onChange={(v) => set("frame", { background: v })} options={[{ v: "blur", t: "Blurred video" }, { v: "color", t: "Color" }, { v: "gradient", t: "Gradient" }, { v: "image", t: "Picture" }]} />
        {(f.background === "color" || f.background === "gradient") && <div className="colors"><ColorField label={f.background === "color" ? "Background color" : "Top"} value={f.background_color} onChange={(v) => set("frame", { background_color: v })} />
          {f.background === "gradient" && <ColorField label="Bottom" value={f.background_color2} onChange={(v) => set("frame", { background_color2: v })} />}</div>}
        {f.background === "image" && <AssetPick kind="image" name="Background picture" value={f.background_image} onChange={(v) => set("frame", { background_image: v })} />}
        <div className="row-fields">
          <Slider label="Margin at the sides" value={f.inset} min={0} max={0.15} step={0.005} show={(v) => (v ? `${(v * 100).toFixed(1)}%` : "none")} onChange={(v) => set("frame", { inset: v })} />
          <Slider label="Rounded corners" value={f.radius} min={0} max={0.1} step={0.005} show={(v) => (v ? `${(v * 100).toFixed(1)}%` : "none")} onChange={(v) => set("frame", { radius: v })} />
        </div>
      </Group>
      {["auto", "split", "stack"].includes(f.layout) && <Group title="Line between panels">
        <Slider label="Thickness" value={f.divider} min={0} max={0.02} step={0.001} show={(v) => (v ? `${(v * 100).toFixed(1)}%` : "none")} onChange={(v) => set("frame", { divider: v })} />
        {f.divider > 0 && <ColorField label="Line color" value={f.divider_color} onChange={(v) => set("frame", { divider_color: v })} />}
      </Group>}
    </>
  );
}

/** The fonts of the app and those uploaded by the user. */
function FontPick({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const { boot, setBoot, toast } = useStore(), file = useRef<HTMLInputElement>(null);
  const own = boot.fonts.find((f) => f.name === value && f.mine);
  const add = async (f?: File) => {
    if (!f) return;
    try {
      const d = new FormData();
      d.append("file", f);
      const x = await upload<{ name: string; fonts: Font[] }>("/api/fonts", d, () => {});
      loadFont(x.fonts.find((y) => y.name === x.name)!);
      setBoot((b) => ({ ...b, fonts: x.fonts }));
      onChange(x.name);
    } catch (e) { toast((e as Error).message, true); }
  };
  return (
    <div className="assets">
      <Pick label="Font" value={value} options={boot.fonts.map((f) => ({ v: f.name, t: f.name.replace(/ (ExtraBold|Bold)$/, ""), font: f.name }))} onChange={onChange} />
      <button type="button" className="btn icon-only" aria-label="Upload a font" title="Upload a font (TTF or OTF)" onClick={() => file.current!.click()}><Icon n="up" /></button>
      {own && <Danger className="btn icon-only quiet" label="Delete this font" confirm="Sure?" onConfirm={async () => { try { const x = await del<{ fonts: Font[] }>(`/api/fonts/${own.file}`); setBoot((b) => ({ ...b, fonts: x.fonts })); onChange("Montserrat ExtraBold"); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" /></Danger>}
      <input ref={file} type="file" hidden accept=".ttf,.otf" onChange={(e) => { add(e.target.files?.[0]); e.target.value = ""; }} />
    </div>
  );
}

function CaptionsTab({ r, set }: T) {
  const c = r.captions, { boot } = useStore();
  return (
    <>
      <Toggle label="Subtitles on the video" value={c.enabled} onChange={(v) => set("captions", { enabled: v })} />
      {c.enabled && <>
        <div className="field"><span className="label">Style</span>
          <div className="looks">
            {LOOKS.map((l) => (
              <button type="button" key={l.name} className="look" aria-pressed={l.v.font === c.font && l.v.animation === c.animation && l.v.accent === c.accent} onClick={() => set("captions", { ...PLAIN, ...l.v })}>
                <span style={{ fontFamily: `"${l.v.font}"`, textTransform: l.v.uppercase ? "uppercase" : "none", letterSpacing: (l.v.spacing ?? 0) / 4, fontSize: l.v.animation === "word" ? 26 : l.v.size! > 4.4 ? 22 : l.v.animation === "plain" ? 15 : 17 }}>
                  {l.v.animation === "underline" ? <><i style={{ opacity: 0.5, fontStyle: "normal" }}>Like</i> <u style={{ color: l.v.accent }}>this</u></> : l.v.animation === "glow" ? <>Like <b style={{ textShadow: `0 0 8px ${l.v.accent}, 0 0 3px ${l.v.accent}` }}>this</b></> : l.v.plate ? <mark style={{ background: "#33434b" }}>Like <b style={{ color: l.v.accent }}>this</b></mark> : l.v.animation === "box" ? <>Like <mark style={{ background: l.v.accent }}>this</mark></> : l.v.animation === "word" ? "Like" : <>Like <b style={{ color: l.v.accent }}>this</b></>}
                </span>{l.name}
              </button>
            ))}
          </div>
        </div>
        <div className="row-fields">
          <FontPick value={c.font} onChange={(v) => set("captions", { font: v })} />
          <Pick label="Animation" value={c.animation} onChange={(v) => set("captions", { animation: v })} options={[
            { v: "highlight", t: "Spoken word in color" }, { v: "underline", t: "Spoken word underlined" }, { v: "box", t: "Spoken word in a box" }, { v: "glow", t: "Spoken word glows" }, { v: "karaoke", t: "Karaoke, color flows through" },
            { v: "word", t: "One word at a time" }, { v: "reveal", t: "Words build up" }, { v: "plain", t: "No animation" }]} />
        </div>
        <Pick label="Language" value={c.translate} onChange={(v) => set("captions", { translate: v })} options={[{ v: "", t: "As spoken in the video" }, ...Object.entries(boot.languages).map(([v, t]) => ({ v, t: `Translate into ${t}` }))]}
          hint={!c.translate ? undefined : boot.ai ? "The subtitles and the title are translated by the AI from Settings. You can correct every line in the clip editor." : "The subtitles and the title are translated on this computer, for free. The first time, the model for that language is downloaded (0.5 to 1.3 GB). You can correct every line in the clip editor."} />
        <Group title="Text">
          <div className="row-fields">
            <Slider label="Size" value={c.size} min={1.5} max={10} step={0.1} show={(v) => v.toFixed(1)} onChange={(v) => set("captions", { size: v })} />
            <Slider label="Height on screen" value={c.y} min={0.05} max={0.95} step={0.005} show={(v) => (v < 0.35 ? "top" : v > 0.65 ? "bottom" : "middle") + ` ${pct(v)}`} onChange={(v) => set("captions", { y: v })} />
            {c.animation !== "word" && <Slider label="Words on screen" value={c.max_words} min={1} max={12} onChange={(v) => set("captions", { max_words: v })} />}
            <Slider label="Letter spacing" value={c.spacing} zero={0} min={-3} max={12} step={0.5} show={(v) => (v ? String(v) : "normal")} onChange={(v) => set("captions", { spacing: v })} />
            <Slider label="Tilt" value={c.angle} zero={0} min={-12} max={12} step={0.5} show={(v) => (v ? `${v > 0 ? "+" : ""}${v}°` : "straight")} onChange={(v) => set("captions", { angle: v })} />
          </div>
          <div className="row-fields">
            <Seg label="Alignment" value={c.align} onChange={(v) => set("captions", { align: v })} options={[{ v: "left", t: "Left" }, { v: "center", t: "Center" }, { v: "right", t: "Right" }]} />
            {c.animation !== "word" && <Seg label="Lines" value={c.lines} onChange={(v) => set("captions", { lines: v })} options={[{ v: 1, t: "One" }, { v: 2, t: "Two at most" }]} />}
          </div>
          <small className="hint">You can also drag the text, the title and the logo directly on the picture.</small>
          <Toggle label="Uppercase" value={c.uppercase} onChange={(v) => set("captions", { uppercase: v })} />
          <Toggle label="Keep punctuation" value={c.punctuation} onChange={(v) => set("captions", { punctuation: v })} />
          <Toggle label="On the line between panels" hint="When the screen is split in two, the text does not cover the faces." value={c.smart} onChange={(v) => set("captions", { smart: v })} />
        </Group>
        <Group title="Color">
          <div className="colors">
            <ColorField label="Text" value={c.color} onChange={(v) => set("captions", { color: v })} />
            <ColorField label="Accent" value={c.accent} onChange={(v) => set("captions", { accent: v })} />
            <ColorField label="Outline" value={c.outline} onChange={(v) => set("captions", { outline: v })} />
          </div>
          <div className="row-fields">
            <Slider label="Outline" value={c.outline_width} min={0} max={20} show={(v) => (v ? String(v) : "none")} onChange={(v) => set("captions", { outline_width: v })} />
            <Slider label="Shadow" value={c.shadow} min={0} max={12} show={(v) => (v ? String(v) : "none")} onChange={(v) => set("captions", { shadow: v })} />
            {["highlight", "underline", "box", "glow"].includes(c.animation) && <Slider label="Fade the other words" value={c.dim} min={0} max={0.9} step={0.05} show={(v) => (v ? pct(v) : "no")} onChange={(v) => set("captions", { dim: v })} />}
          </div>
          <Toggle label="Color the important words" value={c.keywords} onChange={(v) => set("captions", { keywords: v })} />
          <Toggle label="A color for each speaker" hint="The voices are recognized automatically. You can correct them in the clip text." value={c.by_speaker} onChange={(v) => set("captions", { by_speaker: v })} />
          {c.by_speaker && <div className="colors"><ColorField label="Speaker 1" value={c.color} onChange={(v) => set("captions", { color: v })} /><ColorField label="Speaker 2" value={c.color2} onChange={(v) => set("captions", { color2: v })} /><ColorField label="Speaker 3" value={c.color3} onChange={(v) => set("captions", { color3: v })} /></div>}
          <Toggle label="Panel behind the text" value={c.plate} onChange={(v) => set("captions", { plate: v })} />
          {c.plate && <div className="row-fields"><ColorField label="Panel color" value={c.plate_color} onChange={(v) => set("captions", { plate_color: v })} /><Slider label="Panel opacity" value={c.plate_opacity} min={0.1} max={1} step={0.05} show={pct} onChange={(v) => set("captions", { plate_opacity: v })} /></div>}
        </Group>
        <Group title="Movement">
          <Toggle label="Animate the text" hint="The words enter with an effect and the spoken one grows a little." value={c.pop} onChange={(v) => set("captions", { pop: v })} />
          {c.pop && <Seg label="Entrance" value={c.entrance} onChange={(v) => set("captions", { entrance: v })} options={[{ v: "pop", t: "Pop" }, { v: "fade", t: "Fade" }, { v: "rise", t: "From below" }, { v: "drop", t: "From above" }, { v: "blur", t: "Blur" }]} />}
        </Group>
        <Group title="Emoji">
          <Toggle label="Emoji that match the words" hint="Chosen by meaning, in any language, at most one every few seconds. You can change them in the clip text." value={c.emoji} onChange={(v) => set("captions", { emoji: v })} />
          {c.emoji && <div className="row-fields"><Slider label="Emoji size" value={c.emoji_size} min={0.8} max={4} step={0.1} show={(v) => `${v.toFixed(1)}×`} onChange={(v) => set("captions", { emoji_size: v })} />
            <Seg label="Position" value={c.emoji_pos} onChange={(v) => set("captions", { emoji_pos: v })} options={[{ v: "above", t: "Above the text" }, { v: "below", t: "Below" }]} /></div>}
        </Group>
      </>}
    </>
  );
}

/** The controls that the title, the ending and your own texts share. */
export function TitleFields({ x, change }: { x: Omit<Titled, "enabled" | "seconds">; change: (v: Partial<Titled>) => void }) {
  return (
    <>
      <FontPick value={x.font} onChange={(font) => change({ font })} />
      <Seg label="Style" value={x.style} onChange={(style) => change({ style })} options={[{ v: "box", t: "On a box" }, { v: "outline", t: "Outlined" }, { v: "plain", t: "Plain with shadow" }]} />
      <div className="row-fields">
        <Slider label="Size" value={x.size} min={1.2} max={7} step={0.1} show={(v) => v.toFixed(1)} onChange={(size) => change({ size })} />
        <Slider label="Height on screen" value={x.y} min={0.03} max={0.95} step={0.005} show={pct} onChange={(y) => change({ y })} />
      </div>
      <Seg label="Entrance" value={x.entrance} onChange={(entrance) => change({ entrance })} options={[{ v: "pop", t: "Pop" }, { v: "fade", t: "Fade" }, { v: "slide", t: "Slide in" }, { v: "none", t: "None" }]} />
      <div className="colors"><ColorField label="Text" value={x.color} onChange={(color) => change({ color })} />{x.style !== "plain" && <ColorField label={x.style === "box" ? "Box" : "Outline"} value={x.box} onChange={(box) => change({ box })} />}</div>
    </>
  );
}

function HookTab({ r, set }: T) {
  const h = r.hook;
  return (
    <>
      <Toggle label="Title at the start" hint="Written automatically from what is said in the clip. You can change it on each one." value={h.enabled} onChange={(v) => set("hook", { enabled: v })} />
      {h.enabled && <>
        <Slider label="Time on screen" value={h.seconds} min={0} max={15} step={0.5} show={(v) => (v ? `${v} s` : "whole clip")} onChange={(v) => set("hook", { seconds: v })} />
        <TitleFields x={h} change={(v) => set("hook", v)} />
        <Toggle label="Keep it off faces" hint="It moves up or down only where it would cover a face or the subtitles." value={h.smart} onChange={(v) => set("hook", { smart: v })} />
        <Toggle label="Uppercase" value={h.uppercase} onChange={(v) => set("hook", { uppercase: v })} />
      </>}
    </>
  );
}

const CALLS = ["Follow for more", "Follow for part 2", "Full video on my channel", "What do you think?", "Save this for later"];
function EndTab({ r, set }: T) {
  const e = r.end;
  return (
    <>
      <Toggle label="Call to action at the end" hint="A line of text over the last seconds of every clip." value={e.enabled} onChange={(v) => set("end", { enabled: v })} />
      {e.enabled && <>
        <Text label="Text" value={e.text} onChange={(v) => set("end", { text: v.slice(0, 120) })} placeholder={CALLS[0]} />
        <div className="chips">{CALLS.filter((x) => x !== e.text).map((x) => <button type="button" key={x} className="chip small" onClick={() => set("end", { text: x })}>{x}</button>)}</div>
        <Slider label="Time on screen" value={e.seconds} min={0.5} max={15} step={0.5} show={(v) => `last ${v} s`} onChange={(v) => set("end", { seconds: v })} />
        <TitleFields x={e} change={(v) => set("end", v)} />
      </>}
    </>
  );
}

const SFX = [{ v: "none", t: "None" }, { v: "whoosh", t: "Whoosh" }, { v: "pop", t: "Pop" }, { v: "click", t: "Click" }, { v: "ding", t: "Ding" }];
const hear = (kind: string) => { if (kind !== "none") new Audio(`/api/sfx/${kind}`).play().catch(() => {}); };
function MovesTab({ r, set }: T) {
  const c = r.cuts, a = r.audio, secs = (v: number) => (v ? `${v.toFixed(1)} s` : "none");
  return (
    <>
      <Group>
        <Seg label="Effect when the shot changes or a new idea starts" value={c.transition} onChange={(v) => set("cuts", { transition: v })} options={Object.entries(MOVES).map(([v, t]) => ({ v, t: t || "None" }))} />
        <div className="with-btn"><Seg label="Sound effect" value={a.sfx} onChange={(v) => { set("audio", { sfx: v }); hear(v); }} options={SFX} />
          {a.sfx !== "none" && <button type="button" className="btn quiet" onClick={() => hear(a.sfx)}><Icon n="sound" />Listen</button>}</div>
        {(c.transition !== "none" || a.sfx !== "none") && <div className="row-fields">
          {a.sfx !== "none" && <Slider label="Effect volume" value={a.sfx_volume} min={0.05} max={1} step={0.05} show={pct} onChange={(v) => set("audio", { sfx_volume: v })} />}
          <Slider label="Time between two effects" value={c.transition_gap} min={1} max={30} step={0.5} show={(v) => `at least ${v} s`} onChange={(v) => set("cuts", { transition_gap: v })} />
        </div>}
        <small className="hint">The sounds are made by the app itself, so they need no license.</small>
      </Group>
      <Group title="Fades">
        <div className="row-fields">
          <Slider label="Fade in at the start" value={c.fade_in} min={0} max={2} step={0.1} show={secs} onChange={(v) => set("cuts", { fade_in: v })} />
          <Slider label="Fade out at the end" value={c.fade_out} min={0} max={2} step={0.1} show={secs} onChange={(v) => set("cuts", { fade_out: v })} />
        </div>
      </Group>
    </>
  );
}

function CutsTab({ r, set }: T) {
  const c = r.cuts;
  return (
    <>
      <Toggle label="Remove pauses" hint="The pace goes up without losing anything that is said." value={c.remove_silence} onChange={(v) => set("cuts", { remove_silence: v })} />
      {c.remove_silence && <Slider label="Cut pauses longer than" value={c.max_pause} min={0.15} max={2} step={0.05} show={(v) => `${v.toFixed(2)} s`} onChange={(v) => set("cuts", { max_pause: v })} />}
      {c.remove_silence && <Slider label="Breathing room around words" value={c.breath} min={0.02} max={0.4} step={0.01} show={(v) => (v < 0.08 ? "tight" : v > 0.2 ? "relaxed" : "natural") + ` ${v.toFixed(2)} s`} onChange={(v) => set("cuts", { breath: v })} />}
      <Toggle label="Remove filler words" hint="“um”, “uh”, “ăă”, “îî”" value={c.remove_fillers} onChange={(v) => set("cuts", { remove_fillers: v })} />
      <Slider label="Speed" value={c.speed} min={0.5} max={2} step={0.05} show={(v) => `${v.toFixed(2)}×`} onChange={(v) => set("cuts", { speed: v })} />
    </>
  );
}

const ASSET = { music: { t: "Background music", none: "No music", accept: "audio/*" }, image: { t: "Logo", none: "None", accept: "image/png,image/jpeg,image/webp" }, lut: { t: "LUT", none: "No LUT", accept: ".cube" }, video: { t: "Video", none: "None", accept: "video/*" } };
function AssetPick({ kind, name, value, onChange }: { kind: Asset["kind"]; name?: string; value: string; onChange: (v: string) => void }) {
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
      <Pick label={name ?? ASSET[kind].t} value={items.some((a) => a.id === value) ? value : ""} onChange={onChange}
        options={[{ v: "", t: ASSET[kind].none }, ...items.map((a) => ({ v: a.id, t: a.name }))]} />
      <button type="button" className="btn" disabled={busy} onClick={() => file.current!.click()}><Icon n="up" />{busy ? "Uploading" : "Upload"}</button>
      {value && items.some((a) => a.id === value) && <button type="button" className="btn icon-only quiet" aria-label="Delete from library" title="Delete from library"
        onClick={async () => { try { const x = await del<{ library: Asset[] }>(`/api/library/${value}`); setBoot((b) => ({ ...b, library: x.library })); onChange(""); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" /></button>}
      <input ref={file} type="file" hidden accept={ASSET[kind].accept} onChange={(e) => { add(e.target.files?.[0]); e.target.value = ""; }} />
    </div>
  );
}

function AudioTab({ r, set }: T) {
  const a = r.audio;
  return (
    <>
      <Group title="Voice">
        <Slider label="Reduce background noise" value={a.clean} min={0} max={1} step={0.05} show={(v) => (v ? pct(v) : "off")} onChange={(v) => set("audio", { clean: v })} />
        {a.clean > 0 && <Seg label="How" value={a.cleaner} onChange={(v) => set("audio", { cleaner: v })} options={[{ v: "studio", t: "Studio", tip: "A neural model that keeps only the voice" }, { v: "light", t: "Light", tip: "A simple filter, good for a steady hum" }]} />}
        <Slider label="Clearer voice" value={a.clarity} min={0} max={1} step={0.05} show={(v) => (v ? pct(v) : "off")} onChange={(v) => set("audio", { clarity: v })} />
        <small className="hint">You will hear these after rendering. Studio also removes traffic, music and crowds from behind the voice; at 100% nothing else is left.</small>
        <Toggle label="Even volume" hint="Measures every clip and brings it to the same level." value={a.normalize} onChange={(v) => set("audio", { normalize: v })} />
        {a.normalize && <Seg label="Level" value={a.loudness} onChange={(v) => set("audio", { loudness: v })} options={[{ v: -11, t: "Loud", tip: "-11 LUFS" }, { v: -14, t: "Social media", tip: "-14 LUFS" }, { v: -16, t: "Podcast", tip: "-16 LUFS" }, { v: -23, t: "TV", tip: "-23 LUFS" }]} />}
      </Group>
      <Group title="Music">
      <AssetPick kind="music" value={a.music} onChange={(v) => set("audio", { music: v })} />
      {a.music && <>
        <Slider label="Music volume" value={a.music_volume} min={0} max={1} step={0.01} show={pct} onChange={(v) => set("audio", { music_volume: v })} />
        <Slider label="Start the song at" value={a.music_start} min={0} max={240} step={1} show={(v) => (v ? clock(v) : "the beginning")} onChange={(v) => set("audio", { music_start: v })} />
        <Toggle label="Lower the music while someone speaks" value={a.duck} onChange={(v) => set("audio", { duck: v })} />
      </>}
      </Group>
      <Seg label="Swear words" value={a.censor} onChange={(v) => set("audio", { censor: v })} options={[{ v: "off", t: "Keep them" }, { v: "mute", t: "Mute" }, { v: "beep", t: "Beep" }]} />
    </>
  );
}

function BrandTab({ r, set }: T) {
  const b = r.brand;
  return (
    <>
      <Text label="Your handle on the video" value={b.handle} placeholder="@your_name" onChange={(v) => set("brand", { handle: v.slice(0, 60) })} hint="{channel} becomes the name of the channel the video comes from." />
      {!b.handle.includes("{channel}") && <div className="chips"><button type="button" className="chip small" onClick={() => set("brand", { handle: "Credit: {channel}" })}><Icon n="plus" />Credit the channel</button></div>}
      {b.handle.trim() && <Slider label="Handle height on screen" value={b.handle_y} min={0.03} max={0.97} step={0.005} show={pct} onChange={(v) => set("brand", { handle_y: v })} />}
      <AssetPick kind="image" value={b.logo} onChange={(v) => set("brand", { logo: v })} />
      {b.logo && <>
        <Seg label="Position" value={b.logo_pos} onChange={(v) => set("brand", { logo_pos: v })} options={[{ v: "tl", t: "Top left" }, { v: "tr", t: "Top right" }, { v: "bl", t: "Bottom left" }, { v: "br", t: "Bottom right" }, { v: "free", t: "Anywhere", tip: "Drag it on the picture" }]} />
        {b.logo_pos === "free" && <div className="row-fields"><Slider label="Left-right" value={b.logo_x} min={0} max={1} step={0.005} show={pct} onChange={(v) => set("brand", { logo_x: v })} /><Slider label="Up-down" value={b.logo_y} min={0} max={1} step={0.005} show={pct} onChange={(v) => set("brand", { logo_y: v })} /></div>}
        <div className="row-fields">
          <Slider label="Size" value={b.logo_size} min={0.04} max={0.6} step={0.01} show={pct} onChange={(v) => set("brand", { logo_size: v })} />
          <Slider label="Opacity" value={b.logo_opacity} min={0.1} max={1} step={0.05} show={pct} onChange={(v) => set("brand", { logo_opacity: v })} />
        </div>
      </>}
      <Toggle label="Sound wave" hint="Bars that move with the voice. Good for podcasts without a picture, where it turns on by itself." value={b.wave} onChange={(v) => set("brand", { wave: v })} />
      {b.wave && <><div className="row-fields"><Slider label="Wave height" value={b.wave_height} min={0.02} max={0.4} step={0.01} show={pct} onChange={(v) => set("brand", { wave_height: v })} />
        <Slider label="Wave width" value={b.wave_width} min={0.2} max={1} step={0.02} show={pct} onChange={(v) => set("brand", { wave_width: v })} /></div>
        <Slider label="Wave position" value={b.wave_y} min={0.05} max={0.95} step={0.005} show={pct} onChange={(v) => set("brand", { wave_y: v })} />
        <ColorField label="Wave color" value={b.wave_color} onChange={(v) => set("brand", { wave_color: v })} /></>}
      <Toggle label="Progress bar" value={b.progress} onChange={(v) => set("brand", { progress: v })} />
      {b.progress && <><div className="row-fields"><Seg label="Bar position" value={b.progress_pos} onChange={(v) => set("brand", { progress_pos: v })} options={[{ v: "top", t: "Top" }, { v: "bottom", t: "Bottom" }]} />
        <Slider label="Thickness" value={b.progress_height} min={0.2} max={3} step={0.1} show={(v) => `${v.toFixed(1)}%`} onChange={(v) => set("brand", { progress_height: v })} /></div>
        <ColorField label="Bar color" value={b.progress_color} onChange={(v) => set("brand", { progress_color: v })} /></>}
      <Group title="Intro and ending" hint="Your own videos, up to a minute long, added to every clip in its format. You will see them after rendering.">
        <AssetPick kind="video" name="Before the clip" value={b.intro} onChange={(v) => set("brand", { intro: v })} />
        <AssetPick kind="video" name="After the clip" value={b.outro} onChange={(v) => set("brand", { outro: v })} />
      </Group>
      <Text label="Ad disclosure" value={b.disclosure} placeholder="#ad" onChange={(v) => set("brand", { disclosure: v })}
        hint="Shown for the first 10 seconds and at the start of the description. Paid campaigns usually require it." />
    </>
  );
}
