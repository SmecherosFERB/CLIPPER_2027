import { useEffect, useRef, useState } from "react";
import { del, post, upload } from "./api";
import { LookSide, Mini } from "./preview";
import { type Change, RecipeEditor } from "./recipe";
import type { Preset, Recipe, Summary } from "./types";
import { Danger, Icon, Toggle, useStore } from "./ui";

const KEY = "clipper.recipe";

const kind = (v: unknown) => (Array.isArray(v) ? "list" : v === null ? "null" : typeof v);
/** Completează rețeta salvată cu valorile noi apărute între versiuni. */
function merge(base: Recipe, saved: any): Recipe {
  const out = structuredClone(base) as any;
  for (const k of Object.keys(out)) {
    if (saved?.[k] === undefined) continue;
    if (kind(out[k]) !== kind(saved[k])) continue;
    out[k] = kind(out[k]) === "object" ? { ...out[k], ...Object.fromEntries(Object.entries(saved[k]).filter(([x, v]) => kind(out[k][x]) === kind(v))) } : saved[k];
  }
  return out;
}

export function useRecipeDraft(base: Recipe): [Recipe, Change, (r: Recipe) => void] {
  const [r, setR] = useState<Recipe>(base);
  const set: Change = (s, v) => setR((x) => ({ ...x, [s]: { ...(x[s] as object), ...v } }));
  return [r, set, setR];
}

export function Presets({ r, setR }: { r: Recipe; setR: (r: Recipe) => void }) {
  const { boot, setBoot, toast } = useStore();
  const [name, setName] = useState<string | null>(null);
  const same = (p: Preset) => JSON.stringify(p.recipe) === JSON.stringify(r);
  const save = async () => {
    try {
      const x = await post<{ presets: Preset[] }>("/api/presets", { name, recipe: r });
      setBoot((b) => ({ ...b, presets: x.presets }));
      toast("Rețetă salvată");
      setName(null);
    } catch (e) { toast((e as Error).message, true); }
  };
  const on = boot.presets.find(same);
  const shelf = useRef<HTMLDivElement>(null);
  useEffect(() => { // rețeta potrivită (de exemplu, cea abia salvată) se vede fără să derulezi tu
    const el = shelf.current?.querySelector<HTMLElement>("[aria-pressed=true]"), box = shelf.current;
    if (el && box && (el.offsetLeft < box.scrollLeft || el.offsetLeft + el.offsetWidth > box.scrollLeft + box.clientWidth)) box.scrollTo({ left: el.offsetLeft - 40, behavior: "smooth" });
  }, [on?.id]);
  return (
    <div className="presets">
      <div className="shelf" ref={shelf}>
        {boot.presets.map((p) => <button type="button" key={p.id} className="preset" aria-pressed={same(p)} onClick={() => setR(structuredClone(p.recipe))}><span className="p-box"><Mini r={p.recipe} /></span><b>{p.name}</b></button>)}
      </div>
      <div className="chips">
        {name === null && !on && <button type="button" className="chip add" onClick={() => setName("")}><Icon n="plus" />Salvează rețeta</button>}
        {on && !on.builtin && <Danger className="chip" confirm="Sigur o ștergi?" onConfirm={async () => { try { const x = await del<{ presets: Preset[] }>(`/api/presets/${on.id}`); setBoot((b) => ({ ...b, presets: x.presets })); } catch (e) { toast((e as Error).message, true); } }}>Șterge rețeta</Danger>}
      </div>
      {name !== null && (
        <form className="inline" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <input autoFocus aria-label="Numele rețetei" value={name} placeholder="Numele rețetei" maxLength={50} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setName(null)} />
          <button className="btn" disabled={!name.trim()}>Salvează</button>
        </form>
      )}
    </div>
  );
}

const TOUCH = matchMedia("(pointer: coarse), (max-width: 640px)").matches;
export function Home() {
  const { boot, toast, projects } = useStore();
  const [r, set, setR] = useRecipeDraft((() => { try { return merge(boot.defaults, JSON.parse(localStorage.getItem(KEY) ?? "null")); } catch { return boot.defaults; } })());
  const [links, setLinks] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState("");
  const [over, setOver] = useState(false);
  const pick = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const { range_start: _a, range_end: _b, query: _c, ...find } = r.find;
    try { localStorage.setItem(KEY, JSON.stringify({ ...r, find })); } catch { /* fără spațiu sau navigare privată */ }
  }, [r]);
  useEffect(() => { // valori rămase de la o versiune mai veche: serverul le aduce la zi, altfel ar refuza videoul
    post<Recipe>("/api/recipe", r).then((x) => JSON.stringify(x) !== JSON.stringify(r) && setR(x)).catch(() => {});
  }, []);
  const urls = links.split(/[\s,]+/).filter(Boolean);
  const n = urls.length + files.length;

  const go = async () => {
    if (!n || busy) return;
    const made: Summary[] = [];
    try {
      if (urls.length) {
        setBusy("Pornesc");
        made.push(...(await post<Summary[]>("/api/projects", { urls, recipe: r })));
        setLinks("");
      }
      for (const f of [...files]) {
        const d = new FormData();
        d.append("recipe", JSON.stringify(r));
        d.append("file", f);
        made.push(await upload<Summary>("/api/uploads", d, (x) => setBusy(x < 1 ? `Încarc ${Math.round(x * 100)}%` : "Verific fișierul")));
        setFiles((fs) => fs.filter((x) => x !== f));
      }
      if (made.length === 1) location.hash = `#/p/${made[0].id}`;
      else toast(`${made.length} videouri puse la rând`);
    } catch (e) { toast((e as Error).message, true); }
    setBusy("");
  };
  const add = (fs: FileList | null) => fs && setFiles((x) => [...x, ...[...fs].filter((f) => !x.some((y) => y.name === f.name && y.size === f.size))]);
  const logo = r.brand.logo ? `/api/library/${r.brand.logo}` : undefined;
  const poster = projects.find((p) => p.duration > 0);

  return (
    <div className="home">
      <h1>Pune un video lung. Primești clipurile bune.</h1>
      {boot.free < 5e9 && <div className="notice"><p>Mai sunt doar {(boot.free / 1e9).toFixed(1).replace(".", ",")} GB liberi pe disc. Un video de o oră are nevoie de cam 3 GB.</p><a className="btn" href="#/setari/spatiu">Fă loc</a></div>}
      <form className={`drop ${over ? "over" : ""}`} onSubmit={(e) => { e.preventDefault(); go(); }}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files.length) add(e.dataTransfer.files); else setLinks((l) => `${l} ${e.dataTransfer.getData("text")}`.trim()); }}>
        <textarea aria-label="Linkuri" rows={Math.min(6, Math.max(1, links.split("\n").length))} value={links} spellCheck={false}
          placeholder={TOUCH ? "Lipește un link YouTube" : "Lipește un link YouTube sau trage un video aici"} onChange={(e) => setLinks(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(); } }} />
        <button type="button" className="btn" onClick={() => pick.current!.click()}><Icon n="up" />Alege fișiere</button>
        <button className="btn primary" disabled={!n || !!busy}>{busy || (n > 1 ? `Taie ${n} videouri` : "Taie în clipuri")}</button>
        <input ref={pick} type="file" hidden multiple accept="video/*,.mkv,.ts,.mts,.flv" onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
        {files.length > 0 && <ul className="files">{files.map((f) => (
          <li key={f.name + f.size}>{f.name}<small>{(f.size / 1048576).toFixed(0)} MB</small><button type="button" className="btn icon-only quiet" aria-label={`Scoate ${f.name}`} onClick={() => setFiles(files.filter((x) => x !== f))}><Icon n="close" /></button></li>
        ))}</ul>}
      </form>
      <p className="dim under">Merg și Twitch, Kick, TikTok, Vimeo și alte site-uri. Mai multe linkuri, câte unul pe rând. Taie doar videouri pe care ai voie să le folosești.</p>

      <div className="config">
        <div>
          <h2>Rețeta</h2>
          <Presets r={r} setR={setR} />
          <RecipeEditor r={r} set={set} />
          <Toggle label="Randează clipurile imediat" hint="Oprit: le vezi întâi pe toate în previzualizare și randezi doar ce alegi." value={r.auto_render} onChange={(v) => setR({ ...r, auto_render: v })} />
        </div>
        <LookSide r={r} logo={logo} poster={poster ? `/api/projects/${poster.id}/poster` : undefined} />
      </div>
    </div>
  );
}
