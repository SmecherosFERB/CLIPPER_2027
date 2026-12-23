import { useEffect, useRef, useState } from "react";
import { del, get, post, put } from "./api";
import type { Settings } from "./types";
import { Pick, Seg, Slider, Text, useStore } from "./ui";

const plan = ([a, b]: [string, string]) => (a === b ? a : `${a} apoi ${b}`);
interface Sys { encoder: string; device: string; models: [string, string]; models_en: [string, string]; data: string }
const ENC: Record<string, string> = { x264: "procesor", nvenc: "placa NVIDIA", videotoolbox: "cipul Apple", qsv: "Intel Quick Sync" };

export function SettingsPage() {
  const { boot, setBoot, toast } = useStore();
  const [s, setS] = useState<Settings>(boot.settings);
  const [sys, setSys] = useState<Sys | null>(null);
  const [testing, setTesting] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const loadSys = () => get<Sys>("/api/system").then(setSys).catch(() => {});
  useEffect(() => { loadSys(); }, []);
  const up = (v: Partial<Settings>) => setS((x) => ({ ...x, ...v }));
  const dirty = JSON.stringify(s) !== JSON.stringify(boot.settings);
  const apply = (n: Settings) => { setS(n); setBoot((b) => ({ ...b, settings: n, ai: n.llm_provider === "anthropic" || (n.llm_provider === "openai" && !!(n.llm_base_url || n.has_key)) })); };
  // separat de formular: ce e modificat și nesalvat acolo rămâne
  const cookies = (has_cookies: boolean) => { up({ has_cookies }); setBoot((b) => ({ ...b, settings: { ...b.settings, has_cookies } })); };
  const save = async (v: Settings = s, extra = {}) => {
    try { apply(await put<Settings>("/api/settings", { values: { ...v, ...extra } })); loadSys(); return true; } catch (e) { toast((e as Error).message, true); return false; }
  };
  const test = async () => {
    setTesting(true);
    if (await save()) try { const x = await post<{ title: string }>("/api/settings/test"); toast(`AI-ul răspunde. Exemplu de titlu: ${x.title}`); } catch (e) { toast((e as Error).message, true); }
    setTesting(false);
  };
  return (
    <form className="settings" onSubmit={async (e) => { e.preventDefault(); if (await save()) toast("Setări salvate"); }}>
      <h1>Setări</h1>
      <section>
        <h2>AI pentru alegerea momentelor</h2>
        <p className="dim">Opțional. Fără AI, clipurile se aleg cu algoritmul local, gratuit. Cu AI, un model citește transcrierea, alege după sens și scrie titluri și descrieri. Transcrierea (doar textul) se trimite la furnizorul ales.</p>
        <Seg label="Furnizor" value={s.llm_provider} onChange={(v) => up({ llm_provider: v, llm_api_key: "", llm_model: "" })} options={[{ v: "none", t: "Fără AI" }, { v: "anthropic", t: "Claude" }, { v: "openai", t: "Alt server sau local" }]} />
        {s.llm_provider !== "none" && <>
          {s.llm_provider === "openai" && <Text label="Adresa serverului" value={s.llm_base_url} onChange={(v) => up({ llm_base_url: v })} placeholder="http://localhost:11434/v1" hint="Orice server compatibil OpenAI: Ollama, LM Studio, OpenRouter, OpenAI." />}
          <Text label="Cheie API" type="password" value={s.llm_api_key} onChange={(v) => up({ llm_api_key: v })} placeholder={s.has_key && s.llm_provider === boot.settings.llm_provider ? "Cheie salvată" : s.llm_provider === "anthropic" ? (s.env_key ? "Se folosește ANTHROPIC_API_KEY" : "sk-ant-...") : "Lasă gol pentru servere locale"} hint="Se păstrează doar pe calculatorul acesta." />
          <Text label="Model" value={s.llm_model} onChange={(v) => up({ llm_model: v })} placeholder={s.llm_provider === "anthropic" ? "claude-opus-5-6" : "qwen2.5:14b"} hint={s.llm_provider === "anthropic" ? "Lasă gol pentru modelul recomandat." : undefined} />
          <div className="actions"><button type="button" className="btn" disabled={testing} onClick={test}>{testing ? "Încerc" : "Salvează și testează"}</button>
            {s.has_key && <button type="button" className="btn quiet" onClick={() => save(s, { clear_key: true })}>Șterge cheia</button>}</div>
        </>}
      </section>
      <section>
        <h2>YouTube și descărcare</h2>
        <Seg label="Calitatea descărcată" value={s.download_height} onChange={(v) => up({ download_height: v })} options={[{ v: 720, t: "720p" }, { v: 1080, t: "1080p" }, { v: 1440, t: "1440p" }, { v: 2160, t: "4K" }]} />
        <Pick label="Contul YouTube din browser" value={s.cookies_browser} onChange={(v) => up({ cookies_browser: v as Settings["cookies_browser"] })} options={[{ v: "", t: "Nu folosi" }, ...["chrome", "firefox", "edge", "brave", "opera", "safari"].map((x) => ({ v: x, t: x[0].toUpperCase() + x.slice(1) }))]}
          hint="Alege-l dacă YouTube cere confirmarea că nu ești robot sau pentru videouri cu restricție de vârstă. Merge când Clipper rulează direct pe calculatorul tău, nu în Docker." />
        <div className="actions">
          <button type="button" className="btn" onClick={() => file.current!.click()}>{s.has_cookies ? "Înlocuiește cookies.txt" : "Încarcă cookies.txt"}</button>
          {s.has_cookies && <button type="button" className="btn quiet" onClick={async () => { try { await del("/api/cookies"); cookies(false); } catch (e) { toast((e as Error).message, true); } }}>Șterge cookies</button>}
          <input ref={file} type="file" hidden accept=".txt" onChange={async (e) => {
            const f = e.target.files?.[0]; e.target.value = "";
            if (!f) return;
            const d = new FormData(); d.append("file", f);
            try { const r = await fetch("/api/cookies", { method: "PUT", body: d }); if (!r.ok) throw new Error((await r.json()).detail); cookies(true); toast("Cookies salvate"); } catch (x) { toast((x as Error).message, true); }
          }} />
        </div>
      </section>
      <section>
        <h2>Viteză și calitate</h2>
        <Seg label="Transcriere" value={s.speech_quality} onChange={(v) => up({ speech_quality: v })} options={[{ v: "fast", t: "Rapidă" }, { v: "balanced", t: "Echilibrată" }, { v: "max", t: "Precisă" }]} />
        <Pick label="Rulează pe" value={s.device} onChange={(v) => up({ device: v })} options={[{ v: "auto", t: "Alege singur" }, { v: "cpu", t: "Procesor" }, { v: "cuda", t: "Placă NVIDIA" }]} />
        <Pick label="Codare video" value={s.encoder} onChange={(v) => up({ encoder: v })} options={[{ v: "auto", t: "Alege singur" }, { v: "x264", t: "Procesor" }, { v: "nvenc", t: "NVIDIA" }, { v: "videotoolbox", t: "Apple" }, { v: "qsv", t: "Intel Quick Sync" }]} />
        <Slider label="Randări în paralel" value={s.render_workers} min={1} max={8} onChange={(v) => up({ render_workers: v })} />
        {sys && <p className="dim">Acum: {plan(sys.models)} pentru română și alte limbi, {plan(sys.models_en)} pentru engleză, codare pe {ENC[sys.encoder]}. Modelele se descarcă singure la prima folosire (cel mare are 1,6 GB). Fișierele sunt în <code>{sys.data}</code>.</p>}
      </section>
      <div className="savebar"><button className="btn primary" disabled={!dirty}>Salvează</button>{dirty && <button type="button" className="btn quiet" onClick={() => setS(boot.settings)}>Renunță</button>}</div>
    </form>
  );
}
