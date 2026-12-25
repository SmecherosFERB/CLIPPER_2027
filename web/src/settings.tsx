import { type ReactNode, useEffect, useRef, useState } from "react";
import { del, get, post, put } from "./api";
import { ChannelsPart } from "./channels";
import { ACCENTS, canNotify, chime, setPrefs, usePrefs } from "./prefs";
import type { Preset, Recipe, Settings } from "./types";
import { copyText, Danger, Group, Icon, type NavItem, Pick, Sections, Seg, Slider, Text, Toggle, useStore } from "./ui";

type Id = "appearance" | "ai" | "youtube" | "channels" | "delivery" | "transcription" | "dictionary" | "performance" | "recipes" | "storage" | "shortcuts" | "versions" | "diagnostics";
const NAV: NavItem<Id>[] = [
  { id: "appearance", name: "Appearance", icon: "brush" }, { id: "ai", name: "Artificial intelligence", icon: "spark" }, { id: "youtube", name: "YouTube", icon: "tube" }, { id: "channels", name: "Channels", icon: "follow" }, { id: "delivery", name: "Delivery", icon: "box" },
  { id: "transcription", name: "Transcription", icon: "mic" }, { id: "dictionary", name: "Dictionary", icon: "book" }, { id: "performance", name: "Performance", icon: "chip" },
  { id: "recipes", name: "Recipes", icon: "frame" }, { id: "storage", name: "Storage", icon: "disk" }, { id: "shortcuts", name: "Shortcuts", icon: "keys" }, { id: "versions", name: "Versions", icon: "info" }, { id: "diagnostics", name: "Diagnostics", icon: "pulse" },
];
const SERVER: Id[] = ["ai", "youtube", "transcription", "dictionary", "performance", "delivery"]; // these have a save button; the rest applies immediately
const plan = ([a, b]: [string, string]) => (a === b ? a : `${a} then ${b}`);
interface Sys { encoder: string; device: string; models: [string, string]; models_en: [string, string]; data: string; versions: Record<string, string>; threads: number; codecs: string[]; local: Record<"meaning" | "speakers" | "studio" | "translate", boolean>; local_busy: boolean }
interface Disk { projects: { id: string; title: string; bytes: number }[]; models: number; library: number; free: number }
const ENC: Record<string, string> = { x264: "the processor", nvenc: "the NVIDIA card", videotoolbox: "the Apple chip", qsv: "Intel Quick Sync" };
const size = (b: number) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(b ? 1 : 0, Math.round(b / 1e6))} MB`);

export function SettingsPage({ at }: { at?: string }) {
  const { boot, setBoot, toast } = useStore();
  const [s, setS] = useState<Settings>(boot.settings);
  const [sys, setSys] = useState<Sys | null>(null);
  const tab = NAV.find((x) => x.id === at)?.id ?? "appearance";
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
    <form className="settings" onSubmit={async (e) => { e.preventDefault(); if (await save()) toast("Settings saved"); }}>
      <h1>Settings</h1>
      <Sections label="Settings" at={tab} go={(id) => { history.replaceState(null, "", `#/settings/${id}`); dispatchEvent(new HashChangeEvent("hashchange")); }} items={NAV}>
        <h2>{NAV.find((n) => n.id === tab)!.name}</h2>
        {tab === "appearance" && <AppPart />}
        {tab === "ai" && <><AiPart {...x} /><LocalPart sys={sys} reload={loadSys} /></>}
        {tab === "youtube" && <TubePart {...x} />}
        {tab === "channels" && <ChannelsPart />}
        {tab === "delivery" && <DeliveryPart {...x} />}
        {tab === "transcription" && <SpeechPart {...x} />}
        {tab === "dictionary" && <WordsPart {...x} />}
        {tab === "performance" && <SpeedPart {...x} />}
        {tab === "recipes" && <PresetsPart />}
        {tab === "storage" && <DiskPart {...x} />}
        {tab === "shortcuts" && <KeysPart />}
        {tab === "versions" && <AboutPart sys={sys} />}
        {tab === "diagnostics" && <ReportPart />}
      </Sections>
      {(SERVER.includes(tab) || dirty) && <div className={`savebar ${dirty ? "on" : ""}`}>
        <button className="btn primary" disabled={!dirty}>Save</button>
        {dirty ? <button type="button" className="btn quiet" onClick={() => setS(boot.settings)}>Discard</button> : <span className="dim">Everything is saved.</span>}
      </div>}
    </form>
  );
}
interface Part { s: Settings; up: (v: Partial<Settings>) => void; save: (v?: Settings, extra?: object) => Promise<boolean>; sys: Sys | null }

function AppPart() {
  const p = usePrefs();
  const { toast } = useStore();
  const notify = async (v: boolean) => {
    if (v && (await Notification.requestPermission()) !== "granted") return toast("The browser blocks notifications for this address.", true);
    setPrefs({ notify: v });
  };
  return (
    <>
      <p className="dim">Applies immediately, in this browser only.</p>
      <Seg label="Theme" value={p.theme} onChange={(theme) => setPrefs({ theme })} options={[{ v: "auto", t: "Same as system" }, { v: "dark", t: "Dark" }, { v: "light", t: "Bright" }]} />
      <div className="field"><span className="label" id="acc">Button color</span>
        <div className="accents" role="radiogroup" aria-labelledby="acc">{ACCENTS.map(([n, c]) => <button type="button" role="radio" key={c} aria-checked={p.accent === c} aria-label={n} title={n} style={{ background: c }} onClick={() => setPrefs({ accent: c })}>{p.accent === c && <Icon n="check" />}</button>)}</div></div>
      <Seg label="Clip size in the list" value={p.cards} onChange={(cards) => setPrefs({ cards })} options={[{ v: "s", t: "Small" }, { v: "m", t: "Medium" }, { v: "l", t: "Large" }]} />
      <Toggle label="Animations" hint="Turn them off if they distract you or if the app feels slow." value={p.motion === "auto"} onChange={(v) => setPrefs({ motion: v ? "auto" : "off" })} />
      <Group title="When clips are ready">
        <div className="with-btn"><Toggle label="Sound" hint="Two short notes, while the app is open." value={p.sound} onChange={(sound) => setPrefs({ sound })} /><button type="button" className="btn quiet" onClick={chime}><Icon n="sound" />Listen</button></div>
        {canNotify() ? <Toggle label="Notification" hint="Only when you are in another tab." value={p.notify} onChange={notify} />
          : <p className="hint">Notifications only work over https or on localhost.</p>}
      </Group>
    </>
  );
}

function AiPart({ s, up, save }: Part) {
  const { boot, toast } = useStore();
  const [testing, setTesting] = useState(false);
  const test = async () => {
    setTesting(true);
    if (await save()) try { const x = await post<{ title: string }>("/api/settings/test"); toast(`The AI is responding. Sample title: ${x.title}`); } catch (e) { toast((e as Error).message, true); }
    setTesting(false);
  };
  return (
    <>
      <p className="dim">Optional. Without AI, clips are picked by the free local algorithm. With AI, a model reads the transcript, chooses by meaning and writes titles and descriptions. The transcript (text only) is sent to the provider you choose.</p>
      <Seg label="Provider" value={s.llm_provider} onChange={(v) => up({ llm_provider: v, llm_api_key: "", llm_model: "" })} options={[{ v: "none", t: "No AI" }, { v: "anthropic", t: "Claude" }, { v: "openai", t: "Other server or local" }]} />
      {s.llm_provider !== "none" && <>
        {s.llm_provider === "openai" && <Text label="Server address" value={s.llm_base_url} onChange={(v) => up({ llm_base_url: v })} placeholder="http://localhost:11434/v1" hint="Any OpenAI-compatible server: Ollama, LM Studio, OpenRouter, OpenAI." />}
        <Text label="API key" type="password" value={s.llm_api_key} onChange={(v) => up({ llm_api_key: v })} placeholder={s.has_key && s.llm_provider === boot.settings.llm_provider ? "Key saved" : s.llm_provider === "anthropic" ? (s.env_key ? "Using ANTHROPIC_API_KEY" : "sk-ant-...") : "Leave empty for local servers"} hint="Stored only on this computer." />
        <Text label="Model" value={s.llm_model} onChange={(v) => up({ llm_model: v })} placeholder={s.llm_provider === "anthropic" ? "claude-opus-5-6" : "qwen2.5:14b"} hint={s.llm_provider === "anthropic" ? "Leave empty for the recommended model." : undefined} />
        <div className="actions"><button type="button" className="btn" disabled={testing} onClick={test}>{testing ? "Testing" : "Save and test"}</button>
          {s.has_key && <button type="button" className="btn quiet" onClick={() => save(s, { clear_key: true })}>Delete key</button>}</div>
      </>}
    </>
  );
}

const LOCAL = [["meaning", "Understands meaning", "Chooses clips and emoji by what is said, in over 50 languages. 135 MB."], ["speakers", "Tells voices apart", "A subtitle color for each person. 29 MB."], ["studio", "Studio voice", "Removes noise and echo. 9 MB."], ["translate", "Translates subtitles", "Into 25 languages. Only downloaded if you choose a language, 0.5 to 1.3 GB."]] as const;
/** The small models that run on this computer. */
function LocalPart({ sys, reload }: { sys: Sys | null; reload: () => void }) {
  const { toast } = useStore();
  useEffect(() => { if (!sys?.local_busy) return; const t = setTimeout(reload, 2000); return () => clearTimeout(t); }, [sys]);
  if (!sys?.local) return null;
  return (
    <Group title="On this computer" hint="Free models that need no account. Nothing is sent anywhere. Each is downloaded the first time it is needed.">
      <ul className="local">{LOCAL.map(([id, name, what]) => <li key={id} className={sys.local[id] ? "on" : ""}><Icon n={sys.local[id] ? "check" : "down"} /><span><b>{name}</b><small>{what}</small></span><em>{sys.local[id] ? "Ready" : "Not downloaded yet"}</em></li>)}</ul>
      {LOCAL.some(([id]) => id !== "translate" && !sys.local[id]) && <div className="actions"><button type="button" className="btn" disabled={sys.local_busy} onClick={async () => { try { await post("/api/models"); reload(); } catch (e) { toast((e as Error).message, true); } }}><Icon n="down" />{sys.local_busy ? "Downloading" : "Download now"}</button></div>}
    </Group>
  );
}

function TubePart({ s, up }: Part) {
  const { setBoot, toast } = useStore();
  const file = useRef<HTMLInputElement>(null);
  // separate from the form: whatever is changed and unsaved there stays
  const cookies = (has_cookies: boolean) => { up({ has_cookies }); setBoot((b) => ({ ...b, settings: { ...b.settings, has_cookies } })); };
  return (
    <>
      <Seg label="Download quality" value={s.download_height} onChange={(v) => up({ download_height: v })} options={[{ v: 720, t: "720p" }, { v: 1080, t: "1080p" }, { v: 1440, t: "1440p" }, { v: 2160, t: "4K" }]} />
      <Toggle label="Long Twitch streams entirely in full quality" hint="Normally a stream over 75 minutes comes as a small copy, to listen, choose and edit, and only the chosen moments in full quality. That is many times faster and smaller." value={s.whole_streams} onChange={(v) => up({ whole_streams: v })} />
      <Group title="If YouTube asks you to sign in" hint="Happens when it thinks you are a robot, or for age-restricted videos. Either option is enough.">
        <Pick label="Browser account" value={s.cookies_browser} onChange={(v) => up({ cookies_browser: v as Settings["cookies_browser"] })} options={[{ v: "", t: "Do not use" }, ...["chrome", "firefox", "edge", "brave", "opera", "safari"].map((x) => ({ v: x, t: x[0].toUpperCase() + x.slice(1) }))]}
          hint="Works when Clipper runs directly on your computer, not in Docker." />
        <div className="actions">
          <button type="button" className="btn" onClick={() => file.current!.click()}><Icon n="up" />{s.has_cookies ? "Replace cookies.txt" : "Upload cookies.txt"}</button>
          {s.has_cookies && <button type="button" className="btn quiet" onClick={async () => { try { await del("/api/cookies"); cookies(false); } catch (e) { toast((e as Error).message, true); } }}>Delete cookies</button>}
          <input ref={file} type="file" hidden accept=".txt" onChange={async (e) => {
            const f = e.target.files?.[0]; e.target.value = "";
            if (!f) return;
            const d = new FormData(); d.append("file", f);
            try { await put("/api/cookies", d); cookies(true); toast("Cookies saved"); } catch (x) { toast((x as Error).message, true); }
          }} />
        </div>
      </Group>
    </>
  );
}

const SpeechPart = ({ s, up, sys }: Part) => (
  <>
    <Seg label="Accuracy" value={s.speech_quality} onChange={(v) => up({ speech_quality: v })} options={[{ v: "fast", t: "Fast" }, { v: "balanced", t: "Balanced" }, { v: "max", t: "Accurate" }]} />
    <Pick label="Runs on" value={s.device} onChange={(v) => up({ device: v })} options={[{ v: "auto", t: "Choose automatically" }, { v: "cpu", t: "Processor" }, { v: "cuda", t: "NVIDIA card" }]} />
    {sys && <Facts rows={[["English", plan(sys.models_en)], ["Other languages", plan(sys.models)], ["Currently running on", sys.device === "cuda" ? "the NVIDIA card" : "the processor"]]} />}
    <p className="hint">Models download on their own the first time they are used. The large one is 1.6 GB.</p>
  </>
);

const WordsPart = ({ s, up }: Part) => (
  <>
    <Text label="Names and terms" multi={4} value={s.vocabulary} onChange={(v) => up({ vocabulary: v.slice(0, 600) })} placeholder="Marques Brownlee, Dockge, San Francisco" hint="Helps the transcription spell them correctly. Used for videos added from now on." />
    <Text label="Words to censor" multi={4} value={s.censor_words} onChange={(v) => up({ censor_words: v.slice(0, 600) })} placeholder="words separated by commas" hint="Added to the built-in list of swear words. Turn censoring on in the recipe, under Sound." />
  </>
);

const SpeedPart = ({ s, up, sys }: Part) => (
  <>
    <Pick label="Video encoding" value={s.encoder} onChange={(v) => up({ encoder: v })} options={[{ v: "auto", t: "Choose automatically" }, { v: "x264", t: "Processor" }, { v: "nvenc", t: "NVIDIA" }, { v: "videotoolbox", t: "Apple" }, { v: "qsv", t: "Intel Quick Sync" }]} />
    <Slider label="Parallel renders" value={s.render_workers} min={1} max={8} onChange={(v) => up({ render_workers: v })} />
    <p className="hint">Rendering several clips at once only helps with a powerful processor or a video card. If the server freezes, go down to 1.</p>
    {sys && <Facts rows={[["Currently encoding on", ENC[sys.encoder]], ["Threads", String(sys.threads)], ["Available formats", sys.codecs.map((c) => ({ h264: "H.264", hevc: "HEVC", av1: "AV1" })[c]).join(", ")]]} />}
  </>
);

function PresetsPart() {
  const { boot, setBoot, toast } = useStore();
  const mine = boot.presets.filter((p) => !p.builtin);
  const file = useRef<HTMLInputElement>(null);
  const out = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(mine.map(({ name, recipe }) => ({ name, recipe })), null, 1)], { type: "application/json" }));
    a.download = "clipper_recipes.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const load = async (f: File) => {
    try {
      const list = JSON.parse(await f.text()) as { name: string; recipe: Recipe }[];
      if (!Array.isArray(list) || !list.every((x) => typeof x?.name === "string" && x.recipe)) throw new Error("The file contains no Clipper recipes.");
      let presets: Preset[] = boot.presets;
      for (const { name, recipe } of list) presets = (await post<{ presets: Preset[] }>("/api/presets", { name, recipe })).presets;
      setBoot((b) => ({ ...b, presets }));
      toast(list.length === 1 ? "Recipe added" : `${list.length} recipes added`);
    } catch (e) { toast(e instanceof SyntaxError ? "The file is not JSON." : (e as Error).message, true); }
  };
  return (
    <>
      <p className="dim">{mine.length ? "Recipes you have saved. You can move them to another computer with a file." : "You have not saved any recipes yet. Adjust the settings on the start page, then press Save recipe."}</p>
      {mine.length > 0 && <ul className="rows">{mine.map((p) => <li key={p.id}><span>{p.name}</span><Danger className="btn quiet" confirm="Are you sure?" onConfirm={async () => { try { const x = await del<{ presets: Preset[] }>(`/api/presets/${p.id}`); setBoot((b) => ({ ...b, presets: x.presets })); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" />Delete</Danger></li>)}</ul>}
      <div className="actions">
        {mine.length > 0 && <button type="button" className="btn" onClick={out}><Icon n="down" />Save to a file</button>}
        <button type="button" className="btn" onClick={() => file.current!.click()}><Icon n="up" />Add from a file</button>
        <input ref={file} type="file" hidden accept=".json,application/json" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) load(f); }} />
      </div>
    </>
  );
}

function DeliveryPart({ s, up }: Part) {
  const { toast } = useStore();
  const [busy, setBusy] = useState(false);
  const test = async () => {
    setBusy(true);
    try { await post("/api/settings/message", { url: s.webhook }); toast("Message sent. Check that it arrived."); } catch (e) { toast((e as Error).message, true); }
    setBusy(false);
  };
  return (
    <>
      <p className="dim">What happens to finished clips when you are not at the screen. Made for followed channels, but works for every video.</p>
      <Group title="Copy to a folder">
        <Text label="Folder" value={s.out_folder} placeholder="/clips" onChange={(out_folder) => up({ out_folder })}
          hint="Every finished clip is copied here, in a folder for each video, named as set in Export. If you render a clip again, its copy is replaced. In Docker, first add the folder under volumes in the compose file." />
      </Group>
      <Group title="Send a message">
        <Text label="Webhook address" value={s.webhook} placeholder="https://discord.com/api/webhooks/..." onChange={(webhook) => up({ webhook })}
          hint="Discord, Slack, Telegram, ntfy, or any address that accepts JSON (n8n, Home Assistant). The message holds the video name and the titles of its clips. For Telegram: https://api.telegram.org/bot<token>/sendMessage?chat_id=<number>" />
        <div className="actions"><button type="button" className="btn" disabled={!s.webhook.trim() || busy} onClick={test}><Icon n="sound" />{busy ? "Sending" : "Send a test message"}</button></div>
      </Group>
    </>
  );
}

function DiskPart({ s, up }: Part) {
  const { toast } = useStore();
  const [d, setD] = useState<Disk | null>(null);
  const load = () => get<Disk>("/api/storage").then(setD).catch((e) => toast(e.message, true));
  useEffect(() => { load(); }, []);
  if (!d) return <p className="dim">Measuring</p>;
  const videos = d.projects.reduce((a, p) => a + p.bytes, 0), total = videos + d.models + d.library || 1, top = d.projects[0]?.bytes || 1;
  const parts: [string, number, string][] = [["Videos and clips", videos, "var(--accent)"], ["Transcription models", d.models, "var(--audience)"], ["Music, logos and intros", d.library, "var(--value)"]];
  return (
    <>
      <div className="disk"><p><strong>{size(total)}</strong> used, {size(d.free)} free</p>
        <div className="disk-bar" aria-hidden>{parts.map(([n, b, c]) => <i key={n} style={{ flexGrow: b / total, background: c }} />)}</div>
        <ul>{parts.map(([n, b, c]) => <li key={n}><i style={{ background: c }} />{n}<span className="dim">{size(b)}</span></li>)}</ul></div>
      {d.projects.length > 0 && <Group title="Videos">
        <ul className="rows">{d.projects.map((p) => <li key={p.id} style={{ "--w": `${(p.bytes / top) * 100}%` } as React.CSSProperties} className="sized"><a href={`#/p/${p.id}`}>{p.title}</a><span className="dim">{size(p.bytes)}</span>
          <Danger className="btn quiet" confirm="Delete it for good?" onConfirm={async () => { try { await del(`/api/projects/${p.id}`); await load(); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" />Delete</Danger></li>)}</ul>
        <p className="hint">Deleting removes the source video and all its clips.</p>
      </Group>}
      <Group title="Old videos">
        <Pick label="Delete videos automatically" value={String(s.keep_days)} onChange={(v) => up({ keep_days: +v })} options={[...new Set([0, 3, 7, 14, 30, 90, s.keep_days])].map((n) => ({ v: String(n), t: n ? `After ${n} days without a change` : "Never" }))}
          hint="Useful when you follow channels. The clips are deleted too, so download the ones you want to keep." />
      </Group>
    </>
  );
}

const KEYS: [string, [string[], string][]][] = [
  ["Anywhere", [[["N"], "New video"], [[","], "Settings"], [["?"], "This list"]]],
  ["In the editor", [[["Space"], "Play or pause"], [["←", "→"], "One second back or forward"], [["I"], "The clip starts here"], [["O"], "The clip ends here"], [["J", "K"], "Previous or next clip"], [["Ctrl", "Z"], "Undo the last change"]]],
  ["On the clip text", [[["Enter"], "Correct the word"], [["Delete"], "Cut or put back"], [["Shift", "click"], "Select up to the pressed word"]]],
];
const KeysPart = () => <>{KEYS.map(([t, rows]) => <Group key={t} title={t}><dl className="keys">{rows.map(([k, what]) => <div key={what}><dt>{k.map((x) => <kbd key={x}>{x}</kbd>)}</dt><dd>{what}</dd></div>)}</dl></Group>)}</>;

function AboutPart({ sys }: { sys: Sys | null }) {
  if (!sys) return <p className="dim">Loading</p>;
  const old = parseInt(sys.versions.ffmpeg) < 7;
  return (
    <>
      {old && <div className="notice"><p>You are using ffmpeg {sys.versions.ffmpeg}, an old version. {"In Docker, press Deploy in Dockge to build the new image. If installed directly, update ffmpeg on your system."}</p></div>}
      <Facts rows={Object.entries(sys.versions)} />
      <p className="hint">Your data is in <code>{sys.data}</code>.</p>
    </>
  );
}
function ReportPart() {
  const { toast } = useStore();
  const [t, setT] = useState("");
  const box = useRef<HTMLPreElement>(null);
  const load = async () => {
    try { const r = await fetch("/api/report"); if (!r.ok) throw 0; setT(await r.text()); } catch { toast("The report cannot be read right now.", true); }
  };
  useEffect(() => { load(); }, []);
  useEffect(() => { box.current?.scrollTo(0, 1e9); }, [t]);
  const save = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([t], { type: "text/plain" }));
    a.download = "clipper_report.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const copy = async () => {
    if (await copyText(t)) toast("Report copied"); else save();
  };
  return (
    <>
      <p className="dim">If something goes wrong, this is where it says what happened. The report contains no keys or passwords, but it does list the links of processed videos.</p>
      <div className="actions"><button type="button" className="btn primary" disabled={!t} onClick={copy}>Copy report</button><button type="button" className="btn" disabled={!t} onClick={save}><Icon n="down" />Save</button><button type="button" className="btn quiet" onClick={load}><Icon n="redo" />Refresh</button></div>
      <pre className="report" ref={box} tabIndex={0} aria-label="Report">{t || "Reading"}</pre>
    </>
  );
}
const Facts = ({ rows }: { rows: [string, ReactNode][] }) => <dl className="facts">{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
