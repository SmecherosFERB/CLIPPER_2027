import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { clock, del, get, megabytes, patch, post, put } from "./api";
import { Editor } from "./editor";
import { Presets, useRecipeDraft } from "./home";
import { LookSide, RATIO } from "./preview";
import { RecipeEditor } from "./recipe";
import { postText } from "./credit";
import type { Clip, Project, Recipe } from "./types";
import { Transcript } from "./transcript";
import { Danger, Dialog, Icon, copyText, reasonText, Score, Share, SIGNALS, STAGE, useStore } from "./ui";

export const topSignal = (c: Clip) => SIGNALS.filter((s) => c.parts[s.id] !== undefined).sort((a, b) => c.parts[b.id]! - c.parts[a.id]!)[0]?.id ?? "flow";
export const mergeRecipe = (r: Recipe, c: Clip): Recipe => {
  const out = structuredClone(r) as any;
  for (const [s, v] of Object.entries(c.overrides)) out[s] = { ...out[s], ...v };
  return out;
};

/** The name of the video, editable in place. */
function Name({ value, fixed, onChange }: { value: string; fixed: boolean; onChange: (v: string) => Promise<boolean> }) {
  const [v, setV] = useState<string | null>(null);
  if (v === null) return <h1>{value}{!fixed && <button type="button" className="btn icon-only quiet rename" aria-label="Rename" title="Rename" onClick={() => setV(value)}><Icon n="edit" /></button>}</h1>;
  return (
    <form className="inline" onSubmit={async (e) => { e.preventDefault(); if (v.trim() === value || await onChange(v)) setV(null); }}>
      <input autoFocus value={v} maxLength={200} aria-label="Video name" onFocus={(e) => e.target.select()} onChange={(e) => setV(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") setV(null); }} />
      <button type="submit" className="btn primary" disabled={!v.trim()}>Rename</button>
      <button type="button" className="btn quiet" onClick={() => setV(null)}>Cancel</button>
    </form>
  );
}

export function ProjectPage({ id, clip }: { id: string; clip?: string }) {
  const { live, epoch, toast } = useStore();
  const [p, setP] = useState<Project | null>(null);
  const [gone, setGone] = useState("");
  const [dialog, setDialog] = useState<"" | "find" | "look">("");
  const [sort, setSort] = useState<"score" | "time">("score");
  const [joining, setJoining] = useState(false);
  const [ticked, setPicked] = useState<Set<string>>(new Set());
  const load = useCallback(() => get<Project>(`/api/projects/${id}`).then((x) => { setP(x); setGone(""); }).catch((e) => (e.status === 404 ? setGone("missing") : setP((old) => { if (!old) setGone(e.message); return old; }))), [id]);
  const ev = live[id];
  useEffect(() => { load(); }, [load, ev?.summary?.status, ev?.summary?.clips, ev?.summary?.preview, epoch]);
  const newer = !!p?.clips.some((c) => (ev?.renders?.[c.id]?.rev ?? 0) > c.rev); // the precise text has arrived in the meantime
  useEffect(() => { if (newer) load(); }, [newer, load]);
  // progress comes through events; the rest of the data stays as loaded
  const view = useMemo(() => {
    if (!p || !ev?.summary) return p;
    return { ...p, status: ev.summary.status, stage: ev.summary.stage, progress: ev.summary.progress, error: ev.summary.error,
      clips: p.clips.map((c) => { const x = ev.renders?.[c.id]; if (!x) return c; const { dirty, rev: _, ...render } = x; return { ...c, dirty, render }; }) };
  }, [p, ev]);
  const picked = new Set(view?.clips.filter((c) => ticked.has(c.id)).map((c) => c.id)); // without clips replaced in the meantime
  if (gone) return <div className="solo"><h1>{gone === "missing" ? "This project no longer exists" : "Cannot open the project"}</h1><p>{gone === "missing" ? "It may have been deleted." : gone}</p>{gone === "missing" ? <a className="btn" href="#/">New video</a> : <button type="button" className="btn primary" onClick={load}>Try again</button>}</div>;
  if (!view) return null;
  const s = view.source;
  const current = clip ? view.clips.find((c) => c.id === clip) : undefined;
  if (current) return <Editor key={current.id} p={view} c={current} onProject={setP} onChange={(c) => setP((x) => x && { ...x, clips: x.clips.map((y) => (y.id === c.id ? { ...c, render: y.render } : y)) })} />;

  const act = async (f: () => Promise<unknown>, ok?: string) => { try { await f(); if (ok) toast(ok); await load(); } catch (e) { toast((e as Error).message, true); } };
  const addClip = (a: number, b: number) => act(async () => { const c = await post<Clip>(`/api/projects/${id}/clips`, { start: a, end: b }); await load(); location.hash = `#/p/${id}/${c.id}`; });
  const working = view.status === "running" || view.status === "queued";
  const clips = [...view.clips].sort((a, b) => (sort === "score" ? b.score - a.score : a.start - b.start));
  const todo = view.clips.filter((c) => (c.dirty || c.render.status !== "done") && !["queued", "running"].includes(c.render.status) && (!picked.size || picked.has(c.id)));
  const done = view.clips.filter((c) => c.render.file && (!picked.size || picked.has(c.id)));
  const busy = view.clips.filter((c) => ["queued", "running"].includes(c.render.status)).length;
  return (
    <div className="project">
      <div className="head">
        <div>
          <Name value={s.title || s.url} fixed={working} onChange={async (title) => { try { await patch(`/api/projects/${id}`, { title }); await load(); return true; } catch (e) { toast((e as Error).message, true); return false; } }} />
          <p className="dim">{[s.channel, s.duration > 0 && clock(s.duration), s.recording ? "sound only" : s.height > 0 && `${s.width}×${s.height}${s.light ? " in the clips, a small copy here" : ""}`].filter(Boolean).join(", ")}</p>
        </div>
        <div className="actions">
          {!working && s.duration > 0 && <button type="button" className="btn" onClick={() => setDialog("find")}><Icon n="search" />Search again</button>}
          {!working && view.clips.length > 0 && <button type="button" className="btn" onClick={() => setDialog("look")}><Icon n="brush" />Restyle all</button>}
          <Danger confirm="Delete everything?" onConfirm={async () => { try { await del(`/api/projects/${id}`); location.hash = "#/"; } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" />Delete</Danger>
        </div>
      </div>

      {working && <Working p={view} stop={() => act(() => post(`/api/projects/${id}/cancel`))} />}
      {(view.status === "error" || view.status === "cancelled") && (
        <div className="notice bad"><p>{view.error || "You stopped work on this video. Everything finished so far was kept."}</p>
          <button type="button" className="btn primary" onClick={() => act(() => post(`/api/projects/${id}/start`))}><Icon n="redo" />Resume</button></div>
      )}
      {view.status === "ready" && view.notes.map((n) => <div key={n} className="notice"><p>{n}</p></div>)}

      {view.curve && s.duration > 0 && !working && <Strip p={view} onAdd={addClip} />}
      {s.duration > 0 && view.status === "ready" && <Transcript p={view} onAdd={addClip} />}

      {view.clips.length > 0 && (!working || view.stage === "polish") && <>
        <div className="bar">
          <h2>{view.clips.length === 1 ? "1 clip" : `${view.clips.length} clips`}</h2>
          {view.clips.length > 1 && <div className="seg small" role="radiogroup" aria-label="Order">
            <button type="button" role="radio" aria-checked={sort === "score"} onClick={() => setSort("score")}>By score</button>
            <button type="button" role="radio" aria-checked={sort === "time"} onClick={() => setSort("time")}>Chronological</button>
          </div>}
          {picked.size > 0 && <button type="button" className="btn quiet" onClick={() => setPicked(new Set())}>{picked.size} selected <Icon n="close" /></button>}
          {picked.size > 0 && !working && <Danger confirm={`Delete ${picked.size === 1 ? "1 clip" : `${picked.size} clips`}?`} onConfirm={() => act(async () => { for (const c of picked) await del(`/api/projects/${id}/clips/${c}`); })}><Icon n="trash" />Delete selected</Danger>}
          <span className="grow" />
          {busy > 0 && !working && <button type="button" className="btn quiet" onClick={() => act(() => post(`/api/projects/${id}/cancel`))}><Icon n="stop" />Stop rendering</button>}
          {todo.length > 0 && !working && <button type="button" className="btn" onClick={() => act(() => post(`/api/projects/${id}/render`, { ids: todo.map((c) => c.id) }))}>Render {todo.length === 1 ? "1 clip" : `${todo.length} clips`}</button>}
          {picked.size > 1 && !working && done.length === picked.size && !busy && <button type="button" className="btn" disabled={joining} title="One after another, in the order shown here" onClick={async () => {
            setJoining(true);
            await act(async () => { location.href = (await post<{ url: string }>(`/api/projects/${id}/join`, { ids: clips.filter((c) => picked.has(c.id)).map((c) => c.id) })).url; });
            setJoining(false);
          }}>{joining ? "Joining" : "Join into one video"}</button>}
          {done.length > 0 && !working && <a className="btn primary" href={`/api/projects/${id}/zip${picked.size ? `?ids=${[...picked].join(",")}` : ""}`}><Icon n="down" />Download {picked.size ? "selected" : "all"}</a>}
        </div>
        <div className="clips">
          {clips.map((c) => <Card key={c.id} p={view} c={c} picked={picked.has(c.id)} onPick={() => setPicked((x) => { const y = new Set(x); if (!y.delete(c.id)) y.add(c.id); return y; })} act={act} />)}
        </div>
      </>}
      {dialog && <RecipeDialog p={view} mode={dialog} onClose={() => setDialog("")} act={act} />}
    </div>
  );
}

const STEPS = ["download", "prepare", "listen", "find", "polish"];
function Working({ p, stop }: { p: Project; stop: () => void }) {
  const steps = p.source.kind === "file" ? STEPS.slice(1) : STEPS;
  const i = steps.indexOf(p.stage);
  return (
    <div className={`working ${p.source.duration > 0 ? "pic" : ""}`}>
      {p.source.duration > 0 && <img src={`/api/projects/${p.id}/poster`} alt="" />}
      <div className="big-progress" role="progressbar" aria-valuenow={Math.round(p.progress * 100)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${p.progress * 100}%` }} /></div>
      <ol>{steps.map((s, k) => <li key={s} className={k < i ? "done" : k === i ? "now" : ""}>{k < i && <Icon n="check" />}{STAGE[s]}</li>)}</ol>
      <div className="foot"><p className="dim">{i < 0 ? "Waiting for the previous video to finish." : `${Math.round(p.progress * 100)}%. You can close this page, the work continues.`}</p>
        <button type="button" className="btn quiet" onClick={stop}><Icon n="stop" />Stop</button></div>
    </div>
  );
}

/** The strip: the potential of the whole video, from which the chosen clips stand out. */
function Strip({ p, onAdd }: { p: Project; onAdd: (a: number, b: number) => Promise<unknown> }) {
  const box = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const [sel, setSel] = useState<[number, number] | null>(null);
  const [making, setMaking] = useState(false);
  const drag = useRef<number | null>(null);
  const dur = p.source.duration, { curve, heat } = p.curve!;
  const line = (v: number[], h: number) => v.map((y, i) => `${((i + 0.5) / v.length) * 1000},${100 - y * h}`).join(" L");
  const [wide, setWide] = useState(0);
  useEffect(() => {
    const o = new ResizeObserver(([x]) => setWide(x!.contentRect.width));
    o.observe(box.current!);
    return () => o.disconnect();
  }, []);
  // in a long video the numbers of neighbors would be written over each other: the best one stays
  const at = (c: Clip) => ((c.start + c.end) / 2 / dur) * wide, told: Clip[] = [];
  for (const c of [...p.clips].sort((a, b) => b.score - a.score)) if (c.score > 0 && told.every((x) => Math.abs(at(x) - at(c)) > 26)) told.push(c);
  const area = `M0,100 L${line(curve, 88)} L1000,100Z`;
  const time = (e: React.PointerEvent) => { const b = box.current!.getBoundingClientRect(); return Math.min(dur, Math.max(0, ((e.clientX - b.left) / b.width) * dur)); };
  return (
    <section className="strip" aria-label="Video potential">
      <div className="strip-box" ref={box}
        onPointerDown={(e) => { if ((e.target as Element).closest("a,button")) return; drag.current = time(e); setSel(null); e.currentTarget.setPointerCapture(e.pointerId); }}
        onPointerMove={(e) => { const t = time(e); setHover(t); if (drag.current !== null && Math.abs(t - drag.current) > dur / 300) setSel([Math.min(t, drag.current), Math.max(t, drag.current)]); }}
        onPointerUp={() => { drag.current = null; }} onPointerLeave={() => setHover(null)}>
        <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden className="s-wave">
          <defs>{p.clips.map((c) => <clipPath id={`k${c.id}`} key={c.id}><rect x={(c.start / dur) * 1000} width={Math.max(2, ((c.end - c.start) / dur) * 1000)} y="0" height="100" /></clipPath>)}</defs>
          <path d={area} className="s-base" />
          {p.clips.map((c) => <path key={c.id} d={area} clipPath={`url(#k${c.id})`} style={{ fill: `var(--${topSignal(c)})` }} />)}
        </svg>
        {heat && <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden className="s-line"><path d={`M${line(heat, 88)}`} className="s-heat" vectorEffect="non-scaling-stroke" /></svg>}
        {p.clips.map((c) => <a key={c.id} href={`#/p/${p.id}/${c.id}`} className="s-clip" style={{ left: `${(c.start / dur) * 100}%`, width: `${((c.end - c.start) / dur) * 100}%` }}
          aria-label={`${c.title || "Clip"}, score ${c.score}, from ${clock(c.start)}`} title={`${c.title}\n${clock(c.start)} – ${clock(c.end)}`}>{told.includes(c) && <b>{c.score}</b>}</a>)}
        {hover !== null && <span className="s-hover" style={{ left: `${(hover / dur) * 100}%` }}><time>{clock(hover)}</time></span>}
        {sel && <span className="s-sel" style={{ left: `${(sel[0] / dur) * 100}%`, width: `${((sel[1] - sel[0]) / dur) * 100}%` }} />}
      </div>
      <div className="strip-foot">
        <time>0:00</time>
        {sel ? <span className="s-new"><b>{clock(sel[0])} – {clock(sel[1])}</b><button type="button" className="btn primary" disabled={making || sel[1] - sel[0] < 2 || sel[1] - sel[0] > 900} onClick={async () => { setMaking(true); await onAdd(...sel); setMaking(false); setSel(null); }}><Icon n="cut" />{making ? "Transcribing" : "Make clip"}</button><button type="button" className="btn quiet" disabled={making} onClick={() => setSel(null)}>Discard</button></span>
          : <span className="dim">{!heat ? "" : p.source.crowd === "clips" ? "The blue line shows where viewers made clips and the chat laughed. " : p.source.crowd ? "The blue line shows where the chat laughed most. " : "The blue line shows what people replayed most on YouTube. "}Drag across the strip to pick a part yourself.</span>}
        <time>{clock(dur)}</time>
      </div>
    </section>
  );
}

function Card({ p, c, picked, onPick, act }: { p: Project; c: Clip; picked: boolean; onPick: () => void; act: (f: () => Promise<unknown>, ok?: string) => void }) {
  const { toast } = useStore();
  const v = useRef<HTMLVideoElement>(null);
  const [on, setOn] = useState(false);
  const r = c.render, base = `/api/projects/${p.id}/clips/${c.id}`;
  const aspect = RATIO[mergeRecipe(p.recipe, c).frame.aspect];
  const codec = mergeRecipe(p.recipe, c).export.codec;
  const why = reasonText(c.reasons);
  const text = postText(mergeRecipe(p.recipe, c), p.source, c.post?.title ?? c.title, c.post?.description ?? c.description, c.hashtags.map((h) => `#${h}`).join(" "));
  const waiting = r.status === "queued" || r.status === "running";
  return (
    <article className={`card ${picked ? "picked" : ""}`}>
      <div className="media" style={{ aspectRatio: Math.max(aspect, 0.5625) }}>
        {r.file && !waiting ? <video ref={v} src={`${base}/video?v=${r.at}`} poster={`${base}/thumb?v=${r.at}`} preload="none" playsInline loop onPlay={() => setOn(true)}
              onError={() => { setOn(false); toast(codec === "h264" ? "The clip could not be played. Render it again." : "This browser cannot play the format chosen in Export. The downloaded file is fine.", true); }} onPause={() => setOn(false)} />
          : <img src={`${base}/thumb?v=${r.at}`} alt="" loading="lazy" />}
        {r.file && !waiting && <button type="button" className={`playpad ${on ? "on" : ""}`} aria-label={on ? "Pause" : `Play ${c.title}`} onClick={() => (on ? v.current!.pause() : v.current!.play())}>{!on && <span><svg viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z" fill="currentColor" /></svg></span>}</button>}
        {waiting && <div className="veil"><b>{r.status === "queued" ? "Queued" : `${Math.round(r.progress * 100)}%`}</b><i style={{ width: `${r.progress * 100}%` }} /></div>}
        <label className="tick"><input type="checkbox" checked={picked} onChange={onPick} aria-label="Select clip" /></label>
        <time className="len">{clock(r.status === "done" && !c.dirty ? r.duration : c.end - c.start)}</time>
      </div>
      <div className="body">
        <div className="line">{c.score > 0 ? <Score score={c.score} parts={c.parts} /> : <span className="dim">Picked by you</span>}<span className="dim at">{clock(c.start)}</span></div>
        <h3><a href={`#/p/${p.id}/${c.id}`}>{c.title || `Moment at ${clock(c.start)}`}</a></h3>
        {why.length > 0 && <p className="why">{why.join(". ")}.</p>}
        {r.status === "error" && <p className="bad">{r.error}</p>}
        {c.dirty && !waiting && <p className="warn">Changed since the last render.</p>}
        <div className="tools">
          <a className="btn" href={`#/p/${p.id}/${c.id}`}><Icon n="edit" />Edit</a>
          {(c.dirty || r.status === "none" || r.status === "error") && !waiting && <button type="button" className="btn" onClick={() => act(() => post(`/api/projects/${p.id}/render`, { ids: [c.id] }))}>Render</button>}
          {r.file && !waiting && !c.dirty && <a className="btn" href={`${base}/video?download=true`} title={megabytes(r.size)}><Icon n="down" />Download</a>}
          {r.file && !waiting && !c.dirty && (r.cover || r.also?.length > 0) && <More base={base} r={r} />}
          {r.file && !waiting && !c.dirty && <Share url={`${base}/video?v=${r.at}`} name={c.title} text={text} />}
          <button type="button" className="btn icon-only quiet" title="Copy the title, description and hashtags" aria-label="Copy post text" onClick={() => copyText(text).then((ok) => toast(ok ? "Text copied" : "The browser does not allow copying here.", !ok))}><Icon n="copy" /></button>
          {!waiting && <Danger className="btn icon-only quiet" label="Delete clip" confirm="Are you sure?" onConfirm={() => act(() => del(base))}><Icon n="trash" /></Danger>}
        </div>
      </div>
    </article>
  );
}

/** The cover and the other formats of a clip. */
export function More({ base, r }: { base: string; r: Clip["render"] }) {
  return (
    <details className="more" onClick={(e) => (e.target as Element).closest("a") && (e.currentTarget.open = false)} onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && (e.currentTarget.open = false)}>
      <summary className="btn icon-only quiet" title="Cover and other formats" aria-label="Cover and other formats"><Icon n="image" /></summary>
      <div>{r.cover && <a href={`${base}/cover?v=${r.at}`} download>Cover picture</a>}{r.also.map((a) => <a key={a} href={`${base}/video?download=true&aspect=${encodeURIComponent(a)}`}>{a} version</a>)}</div>
    </details>
  );
}

function RecipeDialog({ p, mode, onClose, act }: { p: Project; mode: "find" | "look"; onClose: () => void; act: (f: () => Promise<unknown>, ok?: string) => Promise<void> }) {
  const [r, set, setR] = useRecipeDraft(p.recipe);
  const find = mode === "find";
  const lost = p.clips.filter((c) => !c.manual).length;
  return (
    <Dialog title={find ? "Search again" : "Restyle all clips"} onClose={onClose} foot={find
      ? <><p className="dim">{lost ? `The ${lost} clips found automatically will be replaced. The transcript is reused.` : "The transcript is reused, so this is quick."}</p><button type="button" className="btn primary" onClick={() => { onClose(); act(() => post(`/api/projects/${p.id}/start`, { recipe: r })); }}>Find clips</button></>
      : <><p className="dim">Anything you changed on a single clip stays as it is.</p><button type="button" className="btn primary" onClick={() => { onClose(); act(async () => { await put(`/api/projects/${p.id}/recipe`, r); await post(`/api/projects/${p.id}/render`, {}); }); }}>Apply and render</button></>}>
      <div className="config">
        <div><Presets r={r} setR={(x) => setR(find ? x : { ...x, find: r.find })} /><RecipeEditor r={r} set={set} skipFind={!find} film={p.source.file ? { src: `/api/projects/${p.id}/source`, t: p.clips.length ? (p.clips[0].start + p.clips[0].end) / 2 : p.source.duration / 2 } : undefined} /></div>
        <LookSide r={r} set={set} poster={`/api/projects/${p.id}/poster`} logo={r.brand.logo ? `/api/library/${r.brand.logo}` : undefined} />
      </div>
    </Dialog>
  );
}
