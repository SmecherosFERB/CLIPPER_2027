import { StrictMode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { clock, get } from "./api";
import { Home } from "./home";
import { ProjectPage } from "./project";
import { SettingsPage } from "./settings";
import "./style.css";
import type { Boot, Summary } from "./types";
import { Ctx, Icon, STAGE, type Store } from "./ui";

const route = () => location.hash.slice(2).split("/").filter(Boolean);

function App() {
  const [boot, setBootRaw] = useState<Boot | null>(null);
  const [fail, setFail] = useState("");
  const [path, setPath] = useState(route);
  const [projects, setProjects] = useState<Summary[]>([]);
  const [live, setLive] = useState<Store["live"]>({});
  const [toasts, setToasts] = useState<{ id: number; m: string; bad?: boolean }[]>([]);
  const [menu, setMenu] = useState(false);
  const seq = useRef(0);

  const load = useCallback(() => get<Boot>("/api/boot").then((b) => { setBootRaw(b); setProjects(b.projects); setFail(""); }).catch((e) => setFail(e.message)), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const f = () => { setPath(route()); setMenu(false); window.scrollTo(0, 0); };
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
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
    const es = new EventSource("/api/events");
    let first = true;
    es.onopen = () => { if (!first) { setLive({}); load(); } first = false; /* după o repornire, progresul vechi nu mai e valabil */ };
    es.onmessage = (e) => {
      const m = JSON.parse(e.data) as { kind: string; id: string; project?: Summary; renders?: any };
      if (m.kind === "deleted") return setProjects((ps) => ps.filter((p) => p.id !== m.id));
      const s = m.project!;
      setProjects((ps) => (ps.some((p) => p.id === s.id) ? ps.map((p) => (p.id === s.id ? s : p)) : [s, ...ps]));
      setLive((l) => ({ ...l, [m.id]: { summary: s, renders: m.renders, n: (l[m.id]?.n ?? 0) + 1 } }));
    };
    return () => es.close();
  }, [load]);

  const toast = useCallback((m: string, bad?: boolean) => {
    const id = ++seq.current;
    setToasts((t) => [...t.slice(-2), { id, m, bad }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), bad ? 7000 : 3200);
  }, []);
  const setBoot = useCallback<Store["setBoot"]>((f) => setBootRaw((b) => b && f(b)), []);
  const store = useMemo(() => boot && { boot, setBoot, projects, toast, live }, [boot, setBoot, projects, toast, live]);

  if (!store) return (
    <main className="solo">{fail ? <><h1>Clipper nu răspunde</h1><p>{fail}</p><button className="btn primary" onClick={load}>Încearcă din nou</button></> : <p className="dim">Se deschide</p>}</main>
  );
  const [page, id, cid] = path;
  return (
    <Ctx.Provider value={store}>
      <header className="top">
        <button type="button" className="btn icon-only quiet only-small" aria-label="Proiecte" aria-expanded={menu} onClick={() => setMenu(!menu)}><Icon n="menu" /></button>
        <a href="#/" className="logo"><img src="/icon.svg" alt="" />Clipper</a>
        <span className="grow" />
        <a className="btn quiet" href="#/setari" aria-current={page === "setari" ? "page" : undefined}><Icon n="gear" />Setări</a>
      </header>
      <div className="shell">
        <nav className={`bin ${menu ? "open" : ""}`} aria-label="Proiecte">
          <a className="btn wide" href="#/" aria-current={!page ? "page" : undefined}><Icon n="plus" />Video nou</a>
          <ul>
            {projects.map((p) => (
              <li key={p.id}>
                <a href={`#/p/${p.id}`} aria-current={page === "p" && id === p.id ? "page" : undefined}>
                  <span className="poster" style={{ backgroundImage: p.duration ? `url(/api/projects/${p.id}/poster)` : undefined }}>{p.duration > 0 && <time>{clock(p.duration)}</time>}</span>
                  <span className="t"><b>{p.title}</b><small className={p.status === "error" ? "bad" : ""}>{status(p)}</small></span>
                  {(p.status === "running" || p.status === "queued") && <i className="mini" style={{ width: `${p.progress * 100}%` }} />}
                </a>
              </li>
            ))}
          </ul>
          {!projects.length && <p className="dim pad">Aici apar videourile pe care le tai.</p>}
        </nav>
        {menu && <div className="scrim" onClick={() => setMenu(false)} />}
        <main>
          {page === "p" && id ? <ProjectPage key={id} id={id} clip={cid} /> : page === "setari" ? <SettingsPage /> : <Home />}
        </main>
      </div>
      <div className="toasts" role="status">{toasts.map((t) => <div key={t.id} className={t.bad ? "bad" : ""}>{t.m}</div>)}</div>
    </Ctx.Provider>
  );
}

function status(p: Summary) {
  if (p.status === "error") return "Oprit de o eroare";
  if (p.status === "cancelled") return "Oprit";
  if (p.status !== "ready") return `${STAGE[p.stage] ?? p.stage}, ${Math.round(p.progress * 100)}%`;
  if (p.busy) return `Randez, ${p.rendered} din ${p.clips} gata`;
  return p.clips === 1 ? "1 clip" : `${p.clips} clipuri`;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
