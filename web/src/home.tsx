import { useEffect, useRef, useState } from "react";
import { del, get, post, upload } from "./api";
import { Picker } from "./channels";
import { KEY, lastRecipe } from "./draft";
import { LookSide, Mini } from "./preview";
import { type Change, RecipeEditor } from "./recipe";
import type { Follow, Preset, Recipe, Summary } from "./types";
import { Danger, Icon, Toggle, useStore } from "./ui";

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
      toast("Recipe saved");
      setName(null);
    } catch (e) { toast((e as Error).message, true); }
  };
  const on = boot.presets.find(same);
  const shelf = useRef<HTMLDivElement>(null);
  useEffect(() => { // the matching recipe (for example the one just saved) is visible without scrolling
    const el = shelf.current?.querySelector<HTMLElement>("[aria-pressed=true]"), box = shelf.current;
    if (el && box && (el.offsetLeft < box.scrollLeft || el.offsetLeft + el.offsetWidth > box.scrollLeft + box.clientWidth)) box.scrollTo({ left: el.offsetLeft - 40, behavior: "smooth" });
  }, [on?.id]);
  return (
    <div className="presets">
      <div className="shelf" ref={shelf}>
        {boot.presets.map((p) => <button type="button" key={p.id} className="preset" aria-pressed={same(p)} onClick={() => setR(structuredClone(p.recipe))}><span className="p-box"><Mini r={p.recipe} /></span><b>{p.name}</b></button>)}
      </div>
      <div className="chips">
        {name === null && !on && <button type="button" className="chip add" onClick={() => setName("")}><Icon n="plus" />Save recipe</button>}
        {on && !on.builtin && <Danger className="chip" confirm="Delete it for good?" onConfirm={async () => { try { const x = await del<{ presets: Preset[] }>(`/api/presets/${on.id}`); setBoot((b) => ({ ...b, presets: x.presets })); } catch (e) { toast((e as Error).message, true); } }}>Delete recipe</Danger>}
      </div>
      {name !== null && (
        <form className="inline" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <input autoFocus aria-label="Recipe name" value={name} placeholder="Recipe name" maxLength={50} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setName(null)} />
          <button className="btn" disabled={!name.trim()}>Save</button>
        </form>
      )}
    </div>
  );
}

const TOUCH = matchMedia("(pointer: coarse), (max-width: 640px)").matches;
export function Home() {
  const { boot, toast, projects } = useStore();
  const [r, set, setR] = useRecipeDraft(lastRecipe(boot.defaults));
  const [links, setLinks] = useState(() => { // a link shared from another app on the phone, once Clipper is installed there
    const q = new URLSearchParams(location.search), got = `${q.get("url") ?? ""} ${q.get("text") ?? ""}`.match(/https?:\/\/\S+/g);
    if (location.search) history.replaceState(null, "", location.pathname + location.hash);
    return got ? [...new Set(got)].join("\n") : "";
  });
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState("");
  const [over, setOver] = useState(false);
  const [lists, setLists] = useState<string[]>([]), [follows, setFollows] = useState<Follow[]>([]);
  const readFollows = () => { get<Follow[]>("/api/follows").then(setFollows).catch(() => {}); };
  useEffect(readFollows, []);
  const pick = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const { range_start: _a, range_end: _b, query: _c, ...find } = r.find;
    try { localStorage.setItem(KEY, JSON.stringify({ ...r, find })); } catch { /* no storage left, or private browsing */ }
  }, [r]);
  useEffect(() => { // values left over from an older version: the server brings them up to date, otherwise it would refuse the video
    post<Recipe>("/api/recipe", r).then((x) => JSON.stringify(x) !== JSON.stringify(r) && setR(x)).catch(() => {});
  }, []);
  const urls = links.split(/[\s,]+/).filter(Boolean);
  const n = urls.length + files.length;

  const go = async () => {
    if (!n || busy) return;
    const made: Summary[] = [];
    try {
      if (urls.length) {
        setBusy("Starting");
        const sorted = await post<{ videos: string[]; lists: string[] }>("/api/links", { urls });
        if (sorted.videos.length) made.push(...(await post<Summary[]>("/api/projects", { urls: sorted.videos, recipe: r })));
        setLists(sorted.lists);
        setLinks("");
        if (sorted.lists.length && !files.length) { setBusy(""); return void (made.length && toast(made.length > 1 ? `${made.length} videos queued` : "Video queued")); }
      }
      for (const f of [...files]) {
        const d = new FormData();
        d.append("recipe", JSON.stringify(r));
        d.append("file", f);
        made.push(await upload<Summary>("/api/uploads", d, (x) => setBusy(x < 1 ? `Uploading ${Math.round(x * 100)}%` : "Checking the file")));
        setFiles((fs) => fs.filter((x) => x !== f));
      }
      if (made.length === 1 && !lists.length) location.hash = `#/p/${made[0].id}`;
      else toast(`${made.length} videos queued`);
    } catch (e) { toast((e as Error).message, true); }
    setBusy("");
  };
  const add = (fs: FileList | null) => fs && setFiles((x) => [...x, ...[...fs].filter((f) => !x.some((y) => y.name === f.name && y.size === f.size))]);
  const logo = r.brand.logo ? `/api/library/${r.brand.logo}` : undefined;
  const poster = projects.find((p) => p.duration > 0);

  return (
    <div className="home">
      <h1>Drop in a long video. Get the good clips.</h1>
      {boot.free < 5e9 && <div className="notice"><p>Only {(boot.free / 1e9).toFixed(1)} GB left on disk. A one-hour video needs about 3 GB.</p><a className="btn" href="#/settings/storage">Free up space</a></div>}
      <form className={`drop ${over ? "over" : ""}`} onSubmit={(e) => { e.preventDefault(); go(); }}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files.length) add(e.dataTransfer.files); else setLinks((l) => `${l} ${e.dataTransfer.getData("text")}`.trim()); }}>
        <textarea aria-label="Links" rows={Math.min(6, Math.max(1, links.split("\n").length))} value={links} spellCheck={false}
          placeholder={TOUCH ? "Paste a video, channel or podcast link" : "Paste a video, channel, playlist or podcast link, or drop a file here"} onChange={(e) => setLinks(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(); } }} />
        <button type="button" className="btn" onClick={() => pick.current!.click()}><Icon n="up" />Choose files</button>
        <button className="btn primary" disabled={!n || !!busy}>{busy || (n > 1 ? `Cut ${n} videos` : "Cut into clips")}</button>
        <input ref={pick} type="file" hidden multiple accept="video/*,audio/*,.mkv,.ts,.mts,.flv" onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
        {files.length > 0 && <ul className="files">{files.map((f) => (
          <li key={f.name + f.size}>{f.name}<small>{(f.size / 1048576).toFixed(0)} MB</small><button type="button" className="btn icon-only quiet" aria-label={`Remove ${f.name}`} onClick={() => setFiles(files.filter((x) => x !== f))}><Icon n="close" /></button></li>
        ))}</ul>}
      </form>
      <p className="dim under">Twitch, Kick, TikTok, Vimeo and other sites work too, and so do podcasts and other sound files. For several links, put one per line. Only cut videos you are allowed to use.</p>
      {follows.length > 0 && <p className="under follows"><Icon n="follow" /><a href="#/settings/channels">{follows.length === 1 ? `Following ${follows[0].title}` : `Following ${follows.length} channels`}</a>{follows.some((f) => f.error) && <span className="bad">could not be checked</span>}</p>}
      {lists[0] && <Picker key={lists[0]} url={lists[0]} recipe={r} onClose={() => { setLists((x) => x.slice(1)); readFollows(); }} />}

      <div className="config">
        <div>
          <h2>Recipe</h2>
          <Presets r={r} setR={setR} />
          <RecipeEditor r={r} set={set} />
          <Toggle label="Render clips right away" hint="Off: preview them all first and render only the ones you pick." value={r.auto_render} onChange={(v) => setR({ ...r, auto_render: v })} />
        </div>
        <LookSide r={r} set={set} logo={logo} poster={poster ? `/api/projects/${poster.id}/poster` : undefined} />
      </div>
    </div>
  );
}
