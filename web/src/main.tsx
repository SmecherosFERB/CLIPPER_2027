import { StrictMode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { clock, get } from "./api";
import { Home } from "./home";
import { announce } from "./prefs";
import { ProjectPage } from "./project";
import { SettingsPage } from "./settings";
import "./style.css";
import type { Boot, Summary } from "./types";
import { Ctx, Guard, Icon, STAGE, type Store } from "./ui";

/** Addresses saved before version 1.2 keep working. */
const OLD: Record<string, string> = { setari: "settings", aspect: "appearance", transcriere: "transcription", dictionar: "dictionary", performanta: "performance", retete: "recipes", spatiu: "storage", comenzi: "shortcuts", despre: "versions", diagnostic: "diagnostics" };
const route = () => { const p = location.hash.slice(2).split("/").filter(Boolean); return p[0] === "setari" ? p.map((x) => OLD[x] ?? x) : p; };

function App() {
  const [boot, setBootRaw] = useState<Boot | null>(null);
  const [fail, setFail] = useState("");
  const [path, setPath] = useState(route);
  const [projects, setProjects] = useState<Summary[]>([]);
  const [live, setLive] = useState<Store["live"]>({});
  const [toasts, setToasts] = useState<{ id: number; m: string; bad?: boolean }[]>([]);
  const [menu, setMenu] = useState(false), [q, setQ] = useState("");
  const [off, setOff] = useState(false), [epoch, setEpoch] = useState(0), [stale, setStale] = useState(false);
  const build = useRef("");
  const seq = useRef(0), seen = useRef(new Map<string, boolean>());

  const load = useCallback(() => get<Boot>("/api/boot").then((b) => { if (build.current && b.build !== build.current) setStale(true); build.current ||= b.build; setBootRaw(b); setProjects(b.projects); setFail(""); }).catch((e) => setFail(e.message)), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    let at = route();
    const f = () => {
      const to = route(), inside = at[0] === "settings" && to[0] === "settings";
      at = to;
      setPath(to); setMenu(false);
      if (!inside) window.scrollTo(0, 0); // another section of the same page: nothing jumps
    };
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, []);
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || (e.target as Element).closest("input,textarea,select,dialog,[contenteditable]")) return;
      const to = { n: "#/", ",": "#/settings", "?": "#/settings/shortcuts" }[e.key.toLowerCase()];
      if (to) { e.preventDefault(); location.hash = to; }
    };
    addEventListener("keydown", f);
    return () => removeEventListener("keydown", f);
  }, []);
  useEffect(() => {
    if (!boot) return;
    for (const f of boot.fonts) {
      const face = new FontFace(f.name, `url(/fonts/${f.file})`);
      document.fonts.add(face);
      face.load().catch(() => {});
    }
  }, [boot?.version]);
  useEffect(() => {
    let es: EventSource, first = true, timer = 0, late = 0;
    const open = () => {
      es = new EventSource("/api/events");
      es.onopen = () => {
        clearTimeout(late); late = 0; setOff(false);
        if (!first) { setLive({}); setEpoch((n) => n + 1); load(); } // after a restart the old progress is no longer valid
        first = false;
      };
      es.onerror = () => {
        late ||= window.setTimeout(() => setOff(true), 4000); // a network blip is not worth a notice
        if (es.readyState === EventSource.CLOSED) { clearTimeout(timer); timer = window.setTimeout(open, 2500); } // on 502 the browser gives up; we do not
      };
      es.onmessage = heard;
    };
    const heard = (e: MessageEvent) => {
      const m = JSON.parse(e.data) as { kind: string; id: string; project?: Summary; renders?: any };
      if (m.kind === "deleted") return setProjects((ps) => ps.filter((p) => p.id !== m.id));
      const s = m.project!;
      const was = seen.current.get(s.id), working = s.status === "running" || s.status === "queued" || s.busy > 0;
      seen.current.set(s.id, working);
      if (was && !working && s.status === "ready") announce("Your clips are ready", s.title, `#/p/${s.id}`);
      setProjects((ps) => (ps.some((p) => p.id === s.id) ? ps.map((p) => (p.id === s.id ? s : p)) : [s, ...ps]));
      setLive((l) => ({ ...l, [m.id]: { summary: s, renders: m.renders, n: (l[m.id]?.n ?? 0) + 1 } }));
    };
    open();
    return () => { clearTimeout(timer); clearTimeout(late); es.close(); };
  }, [load]);

  const toast = useCallback((m: string, bad?: boolean) => {
    const id = ++seq.current;
    setToasts((t) => [...t.slice(-2), { id, m, bad }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), bad ? 7000 : 3200);
  }, []);
  const setBoot = useCallback<Store["setBoot"]>((f) => setBootRaw((b) => b && f(b)), []);
  const store = useMemo(() => boot && { boot, setBoot, projects, toast, live, epoch }, [boot, setBoot, projects, toast, live, epoch]);

  if (!store) return (
    <main className="solo">{fail ? <><h1>Clipper is not responding</h1><p>{fail}</p><button className="btn primary" onClick={load}>Try again</button></> : <p className="dim">Opening</p>}</main>
  );
  const [page, id, cid] = path;
  const shown = projects.filter((p) => plain(`${p.title} ${p.channel}`).includes(plain(q.trim())));
  return (
    <Ctx.Provider value={store}>
      <header className="top">
        <button type="button" className="btn icon-only quiet only-small" aria-label="Projects" aria-expanded={menu} onClick={() => setMenu(!menu)}><Icon n="menu" /></button>
        <a href="#/" className="logo"><Mark />Clipper</a>
        <span className="grow" />
        <a className="btn quiet" href="#/settings" aria-current={page === "settings" ? "page" : undefined}><Icon n="gear" />Settings</a>
      </header>
      <div className="shell">
        <nav className={`bin ${menu ? "open" : ""}`} aria-label="Projects">
          <a className="btn wide" href="#/" aria-current={!page ? "page" : undefined}><Icon n="plus" />New video</a>
          {(projects.length > 6 || q) && <input className="find" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search videos" aria-label="Search videos" />}
          <ul>
            {shown.map((p) => (
              <li key={p.id}>
                <a href={`#/p/${p.id}`} aria-current={page === "p" && id === p.id ? "page" : undefined}>
                  <span className="poster" style={{ backgroundImage: p.duration ? `url(/api/projects/${p.id}/poster)` : undefined }}>{p.duration > 0 && <time>{clock(p.duration)}</time>}</span>
                  <span className="t"><b>{p.title}</b><small className={p.status === "error" ? "bad" : ""}>{status(p)}</small></span>
                  {(p.status === "running" || p.status === "queued") && <i className="mini" style={{ width: `${p.progress * 100}%` }} />}
                </a>
              </li>
            ))}
          </ul>
          {q && !shown.length && <p className="dim pad">No video matches “{q}”.</p>}
          {!projects.length && <p className="dim pad">The videos you cut will show up here.</p>}
        </nav>
        {menu && <div className="scrim" onClick={() => setMenu(false)} />}
        <main>
          {off && <div className="notice bad" role="alert"><p>Lost the connection to the app. Reconnecting on its own; anything in progress continues on the server.</p></div>}
          {stale && !off && <div className="notice" role="status"><p>The app has been updated.</p><button type="button" className="btn primary" onClick={() => location.reload()}>Reload the page</button></div>}
          <Guard key={path.join("/")}>{page === "p" && id ? <ProjectPage key={id} id={id} clip={cid} /> : page === "settings" ? <SettingsPage at={id} /> : <Home />}</Guard>
        </main>
      </div>
      <div className="toasts" role="status">{toasts.map((t) => <div key={t.id} className={t.bad ? "bad" : ""}>{t.m}</div>)}</div>
    </Ctx.Provider>
  );
}

const Mark = () => <svg className="mark" viewBox="0 0 32 32" aria-hidden><rect x="2" y="12.0" width="4" height="8" rx="2" fill="var(--faint)" /><rect x="8" y="8.5" width="4" height="15" rx="2" fill="var(--faint)" /><rect x="24" y="10.5" width="4" height="11" rx="2" fill="var(--faint)" /><rect x="14" y="2" width="8" height="28" rx="3" fill="var(--accent)" /></svg>;

/** For searching: no accents, no capitals. */
const plain = (t: string) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

function status(p: Summary) {
  if (p.status === "error") return "Stopped by an error";
  if (p.status === "cancelled") return "Stopped";
  if (p.status !== "ready") return `${STAGE[p.stage] ?? p.stage}, ${Math.round(p.progress * 100)}%`;
  if (p.busy) return `Rendering, ${p.rendered} of ${p.clips} done`;
  return p.clips === 1 ? "1 clip" : `${p.clips} clips`;
}

createRoot(document.getElementById("root")!).render(<StrictMode><Guard><App /></Guard></StrictMode>);
