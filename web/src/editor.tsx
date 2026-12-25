import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { clock, get, passing, patch, post } from "./api";
import { GuideButton, LivePlayer, type PlayerApi } from "./preview";
import { mergeRecipe, More, topSignal } from "./project";
import { Inserts } from "./inserts";
import { noteAt, Notes } from "./notes";
import { byHand, handAt, sceneAt, Scenes, withScene } from "./scenes";
import { type Change, RecipeEditor } from "./recipe";
import { credited, postText } from "./credit";
import type { Translation, Clip, Preview, Project, Section, Word, Recipe } from "./types";
import { copyText, Dialog, Icon, reasonText, Score, Share, Text, useStore } from "./ui";

export function Editor({ p, c: initial, onChange, onProject }: { p: Project; c: Clip; onChange: (c: Clip) => void; onProject: (p: Project) => void }) {
  const { toast } = useStore();
  const [c, setC] = useState(initial);
  const [plan, setPlan] = useState<Preview | null>(null);
  const [tab, setTab] = useState<"text" | "look" | "post">("text");
  const [now, setNow] = useState(initial.start);
  const [saving, setSaving] = useState(false);
  const r = mergeRecipe(p.recipe, c);
  // size, place and the like change at once; the times come with the next answer of the server
  const shown = useMemo(() => plan && { ...plan, shots: byHand(plan, c, r), inserts: plan.inserts.flatMap((x) => { const y = c.inserts[x.k]; if (y?.asset !== x.asset) return []; const { s: _, e: __, ...look } = y; return [{ ...x, ...look }]; }) }, [plan, c, p.recipe]);
  const notes = useMemo(() => plan?.notes.flatMap((x) => (c.notes[x.k] ? [{ ...c.notes[x.k], ...x }] : [])), [plan, c.notes]);
  const [note, setNote] = useState(-1); // the text being edited
  const [scene, setScene] = useState(-1);
  const [adding, setAdding] = useState<[number, number] | null>(null);
  const api = useRef<PlayerApi | null>(null);
  const url = `/api/projects/${p.id}/clips/${c.id}`;
  const pending = useRef<Partial<Clip>>({}), timer = useRef(0), seq = useRef(0), chain = useRef<Promise<unknown>>(Promise.resolve()), lost = useRef(0);
  const state = initial.render; // arrives live from the project
  const waiting = state.status === "queued" || state.status === "running";

  const refresh = useCallback(async (again?: boolean) => {
    const n = ++seq.current;
    try { const x = await get<Preview>(`${url}/plan${again ? "?again=true" : ""}`); if (n === seq.current) setPlan(x); } catch (e) { if (n === seq.current) toast((e as Error).message, true); }
  }, [url, toast]);
  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { // the translation is being made: look again until it is ready
    if (!plan?.translation?.busy) return;
    const id = setTimeout(() => refresh(), 2500);
    return () => clearTimeout(id);
  }, [plan, refresh]);

  const flush = useCallback(() => {
    clearTimeout(timer.current);
    chain.current = chain.current.then(async () => {
      // taken only now: while it waits in line the change stays "in progress" and is not erased by the previous response
      const body = pending.current;
      if (!Object.keys(body).length) return;
      pending.current = {};
      try {
        const x = await patch<Clip>(url, body);
        setC((old) => ({ ...x, ...pending.current, render: old.render }) as Clip);
        onChange(x);
        if (body.start !== undefined || body.end !== undefined || body.words || body.lines || body.inserts || body.notes || body.scenes || body.title !== undefined || body.description !== undefined || body.overrides) refresh(); // no await: the preview may take a while, saving does not wait for it
        lost.current = 0;
      } catch (e) {
        if (passing(e) && lost.current < 40) { // the change is not lost: we send it when the server is back
          pending.current = { ...body, ...pending.current };
          if (!lost.current++) toast("Cannot save right now. Retrying on its own; keep this page open.", true);
          clearTimeout(timer.current);
          timer.current = window.setTimeout(() => flushRef.current(), 3000);
        } else {
          toast((e as Error).message, true);
          if (!Object.keys(pending.current).length) get<Project>(`/api/projects/${p.id}`).then((x) => { const y = x.clips.find((k) => k.id === c.id); if (y) { setC(y); onChange(y); setTick((n) => n + 1); } }).catch(() => {}); // show what is actually saved
        }
      }
      if (!Object.keys(pending.current).length) setSaving(false);
    });
    return chain.current;
  }, [url, refresh, onChange, toast]);
  const flushRef = useRef(flush);
  flushRef.current = flush;
  useEffect(() => () => { flushRef.current(); }, []);
  useEffect(() => {
    const f = (e: BeforeUnloadEvent) => { if (Object.keys(pending.current).length) { flushRef.current(); e.preventDefault(); } };
    addEventListener("beforeunload", f);
    return () => removeEventListener("beforeunload", f);
  }, []);

  useEffect(() => {
    if (initial.rev <= c.rev) return;
    setC((old) => ({ ...initial, ...pending.current, render: old.render }) as Clip); // whatever is being typed right now stays
    refresh();
  }, [initial.rev]);

  const past = useRef<{ v: Partial<Clip>; key: string; at: number }[]>([]);
  const [undos, setUndos] = useState(0), [tick, setTick] = useState(0);
  const undo = () => {
    const x = past.current.pop();
    setUndos(past.current.length);
    if (x) { apply(x.v, 0); setTick((n) => n + 1); }
  };
  const edit = (v: Partial<Clip>, wait = 450) => {
    const key = Object.keys(v).sort().join(), last = past.current[past.current.length - 1], at = Date.now();
    if (last?.key === key && at - last.at < 900) last.at = at; // one cursor drag or one typed word = a single step
    else {
      const old: Partial<Clip> = Object.fromEntries(Object.keys(v).map((k) => [k, c[k as keyof Clip]]));
      if (v.start !== undefined || v.end !== undefined) Object.assign(old, { start: c.start, end: c.end, words: c.words });
      past.current = [...past.current.slice(-49), { v: old, key, at }];
      setUndos(past.current.length);
    }
    apply(v, wait);
  };
  const apply = (v: Partial<Clip>, wait: number) => {
    setC((x) => ({ ...x, ...v }));
    setSaving(true);
    pending.current = { ...pending.current, ...v };
    clearTimeout(timer.current);
    timer.current = window.setTimeout(flush, wait);
  };
  const setRecipe: Change = (s, v) => edit({ overrides: { ...c.overrides, [s]: { ...c.overrides[s as Section], ...v } } });

  const share = async () => {
    await flush();
    if (Object.keys(pending.current).length) return; // not saved yet; the message about it is already on screen
    try {
      const x = await post<Project>(`${url}/share`), mine = x.clips.find((k) => k.id === c.id), own = x.clips.filter((k) => Object.keys(k.overrides).length).length;
      onProject(x);
      if (mine) setC((old) => ({ ...mine, render: old.render }));
      past.current = [];
      setUndos(0);
      refresh();
      toast(own ? `All clips look like this one now, except ${own} with ${own > 1 ? "their" : "its"} own settings` : "All clips look like this one now");
    } catch (e) { toast((e as Error).message, true); }
  };

  const undoRef = useRef(undo), keys = useRef({ c, now, edit, hop: (_: number) => location.hash });
  Object.assign(keys.current, { c, now, edit });
  undoRef.current = undo;
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if ((e.target as Element).closest("input,textarea,select,button,a,[contenteditable]")) return;
      if (e.code === "Space") { e.preventDefault(); return api.current?.toggle(); }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const { c, now, edit, hop } = keys.current, k = e.key.toLowerCase();
      if (k === "arrowleft" || k === "arrowright") { e.preventDefault(); api.current?.seek(Math.min(c.end - 0.05, Math.max(c.start, now + (k === "arrowleft" ? -1 : 1)))); }
      if (k === "j" || k === "k") location.hash = hop(k === "j" ? -1 : 1);
      if (k === "i" && c.end - now >= 1) edit({ start: now, end: c.end }, 0);
      if (k === "o" && now - c.start >= 1) edit({ start: c.start, end: now }, 0);
    };
    // Ctrl+Z on buttons too, but not in text fields, where the browser handles undo
    const z = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z" && !(e.target as Element).closest("input,textarea")) { e.preventDefault(); undoRef.current(); }
    };
    addEventListener("keydown", f);
    addEventListener("keydown", z);
    return () => { removeEventListener("keydown", f); removeEventListener("keydown", z); };
  }, []);
  const render = async () => {
    await flush();
    try { await post(`/api/projects/${p.id}/render`, { ids: [c.id] }); } catch (e) { toast((e as Error).message, true); }
  };
  const copy = async () => {
    await flush();
    try {
      const x = await post<Clip>(`${url}/copy`, {});
      onProject(await get<Project>(`/api/projects/${p.id}`));
      location.hash = `#/p/${p.id}/${x.id}`;
      toast("This is the copy. The first version stays as it was.");
    } catch (e) { toast((e as Error).message, true); }
  };
  // same order as in the list: by score
  const order = [...p.clips].sort((a, b) => b.score - a.score), at = order.findIndex((x) => x.id === c.id);
  const hop = (d: number) => `#/p/${p.id}/${order[(at + d + order.length) % order.length].id}`;
  keys.current.hop = hop;
  const fresh = state.status === "done" && !initial.dirty && !saving;
  const [again, setAgain] = useState(0);
  const custom = Object.keys(c.overrides).length > 0;
  return (
    <div className="editor">
      <h1 className="unseen">{c.title}</h1>
      <div className="head">
        <a className="btn quiet" href={`#/p/${p.id}`} title="All clips"><Icon n="grid" />All clips</a>
        {order.length > 1 && <span className="step">
          <a className="btn icon-only quiet" href={hop(-1)} aria-label="Previous clip" title="Previous clip (J)"><Icon n="back" /></a>
          <span className="dim">{at + 1} of {order.length}</span>
          <a className="btn icon-only quiet flip" href={hop(1)} aria-label="Next clip" title="Next clip (K)"><Icon n="back" /></a></span>}
        <span className="grow" />
        <span className="dim" role="status">{saving ? "Saving" : waiting ? (state.status === "queued" ? "Queued for rendering" : `Rendering ${Math.round(state.progress * 100)}%`) : ""}</span>
        {undos > 0 && <button type="button" className="btn quiet" onClick={undo} title="Undo the last change (Ctrl+Z)"><Icon n="undo" />Undo</button>}
        <button type="button" className="btn icon-only quiet" onClick={copy} aria-label="Make a copy of the clip" title="Make a copy, to try another version"><Icon n="copy" /></button>
        {fresh && (state.cover || state.also?.length > 0) && <More base={url} r={state} />}
        {fresh ? <a className="btn primary" href={`${url}/video?download=true`}><Icon n="down" /><span>Download<span className="wide"> clip</span></span></a>
          : <button type="button" className="btn primary" disabled={waiting} onClick={render}>{state.file ? "Render again" : "Render clip"}</button>}
      </div>
      <div className="edit-grid">
        <div className={`monitor a${r.frame.aspect.replace(":", "")}`}>
          <LivePlayer src={`/api/projects/${p.id}/source${p.source.preview ? "?p=1" : ""}`} start={c.start} end={c.end} plan={shown} onCard={(k, y) => edit({ inserts: c.inserts.map((x, i) => (i === k ? { ...x, y } : x)) })} hand={handAt(c, r, now)}
            onHand={(x, y) => { const h = handAt(c, r, now); if (h) { if (h.i < 0) setRecipe("frame", { focus_x: x, focus_y: y }); else edit({ scenes: c.scenes.map((n, i) => (i === h.i ? { ...n, x, y } : n)) }); } }}
            notes={notes} onNote={(k, x, y) => edit({ notes: c.notes.map((n, i) => (i === k ? { ...n, x, y } : n)) })} r={credited(r, p.source)} set={setRecipe} title={plan?.translation ? plan.title : c.title} api={api}
            logo={r.brand.logo ? `/api/library/${r.brand.logo}` : undefined} onTime={(t) => setNow(t)} />
          <GuideButton r={r} />
          <Trim p={p} c={c} now={now} onSeek={(t) => api.current?.seek(t)} onTrim={(start, end) => edit({ start, end }, 150)} length={plan?.length} />
        </div>
        <div className="side">
          <div className="tabs" role="tablist">
            {([["text", "Text"], ["look", "Look"], ["post", "Publish"]] as const).map(([k, t]) => <button type="button" key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{t}</button>)}
          </div>
          {tab === "text" && <Transcript c={c} now={now} onSeek={(t) => api.current?.seek(t)} onWords={(words, emoji) => edit(emoji && !r.captions.emoji ? { words, overrides: { ...c.overrides, captions: { ...c.overrides.captions, emoji: true } } } : { words })} onBounds={(start, end) => edit({ start, end }, 0)} onCover={(s, e) => setAdding([s, e])} covered={c.inserts}
            onNote={(s, e) => { const x = noteAt(c.notes, s, e), all = [...c.notes, x].sort((a, b) => a.s - b.s); edit({ notes: all }); setNote(all.indexOf(x)); }}
            onScene={(s, e) => { const x = sceneAt(s, e), all = withScene(c.scenes, x); edit({ scenes: all }); setScene(all.indexOf(x)); api.current?.seek(s + Math.min(0.5, (e - s) / 2)); }} />}
          {tab === "text" && <Inserts c={c} now={now} onSeek={(t) => api.current?.seek(t)} onChange={(inserts) => edit({ inserts })} adding={adding} setAdding={setAdding} />}
          {tab === "text" && <Notes c={c} now={now} onSeek={(t) => api.current?.seek(t)} onChange={(notes) => edit({ notes })} open={note} setOpen={setNote} />}
          {tab === "text" && <Scenes c={c} now={now} onSeek={(t) => api.current?.seek(t)} onChange={(scenes) => edit({ scenes })} open={scene} setOpen={setScene} />}
          {tab === "text" && plan?.translation && <Translated x={plan.translation} c={c} onSeek={(t) => api.current?.seek(t)} onLines={(lines) => edit({ lines })} onAgain={() => refresh(true)} />}
          {tab === "look" && <>
            {custom && <div className="notice own"><p>This clip has its own settings.</p>{p.clips.length > 1 && <button type="button" className="btn" onClick={share}>Use this look for all clips</button>}<button type="button" className="btn" onClick={() => { edit({ overrides: {} }, 0); setAgain(again + 1); }}>Go back to the shared look</button></div>}
            <RecipeEditor again={again} r={r} set={setRecipe} skipFind initial="captions" film={{ src: `/api/projects/${p.id}/source`, t: now }} />
          </>}
          {tab === "post" && <Post key={tick} c={c} edit={edit} r={r} src={p.source} to={plan?.translation ?? undefined} base={url} video={fresh ? `${url}/video?v=${state.at}` : undefined} srt={fresh && c.words.length ? `${url}/srt` : undefined} />}
        </div>
      </div>
    </div>
  );
}

function Post({ c, edit, r, src, srt, to, base, video }: { base: string; video?: string; to?: Translation; c: Clip; edit: (v: Partial<Clip>) => void; r: Recipe; src: Project["source"]; srt?: string }) {
  const { toast, boot } = useStore();
  const out = (x: string) => to?.lines.find((l) => l.text === x.trim())?.out || x; // copied in the language of the subtitles
  const [tags, setTags] = useState(c.hashtags.map((h) => `#${h}`).join(" "));
  const [ideas, setIdeas] = useState<string[]>([]);
  useEffect(() => { // the title it has now stays in the list, to be able to go back to it
    let on = true;
    get<string[]>(`${base}/titles`).then((x) => { if (on) setIdeas(x.length ? [...new Set([c.title, ...x].filter(Boolean))] : []); }, () => {});
    return () => { on = false; };
  }, [base]);
  const why = reasonText(c.reasons);
  const text = postText(r, src, out(c.title), c.description.split("\n").map(out).join("\n"), tags);
  return (
    <div className="panel">
      <Text label="Title" value={c.title} onChange={(title) => edit({ title })} hint="Also shown on the video during the first seconds." />
      {ideas.length > 0 && <div className="ideas" role="group" aria-label="Other titles from the clip">{ideas.map((x) => <button type="button" key={x} className="btn" aria-pressed={x === c.title} onClick={() => edit({ title: x })}>{x}</button>)}</div>}
      <Text label="Description" multi={4} value={c.description} onChange={(description) => edit({ description })} placeholder="A sentence or a question for your viewers" />
      <Text label="Hashtags" multi={2} value={tags} onChange={(v) => { setTags(v); edit({ hashtags: v.split(/[\s,]+/).map((x) => x.replace(/^#+/, "")).filter(Boolean) }); }} />
      <div><button type="button" className="btn" onClick={() => copyText(text).then((ok) => toast(ok ? "Text copied" : "The browser does not allow copying here.", !ok))}><Icon n="copy" />{to ? `Copy post text in ${boot.languages[to.to]}` : "Copy post text"}</button>{video && <Share url={video} name={c.title} text={text} />}
        {srt && <a className="btn quiet" href={srt}><Icon n="down" />Subtitles as SRT</a>}</div>
      <div className="explain"><span className="label">Continue in another editor</span>
        <p>The cut list opens in DaVinci Resolve, Premiere Pro and Avid, together with the original video.</p>
        <div><a className="btn" href={`${base}/edl`}><Icon n="down" />Cut list (EDL)</a><a className="btn quiet" href={`${base.split("/clips/")[0]}/source?download=true`}><Icon n="down" />Original video</a></div></div>
      {c.score > 0 && <div className="explain"><span className="label">Why it was picked</span><Score big score={c.score} parts={c.parts} />{why.length > 0 && <p>{why.join(". ")}.</p>}
        <small className="hint">The score compares moments within this video. It does not guarantee views.</small></div>}
    </div>
  );
}

/** Text that cuts video: press a word to jump there, select several to take them out. */
function Transcript({ c, now, onSeek, onWords, onBounds, onCover, onNote, onScene, covered }: { onScene: (s: number, e: number) => void; onCover: (s: number, e: number) => void; onNote: (s: number, e: number) => void; covered: Clip["inserts"]; c: Clip; now: number; onSeek: (t: number) => void; onWords: (w: Word[], emoji?: boolean) => void; onBounds: (a: number, b: number) => void }) {
  const [a, setA] = useState<number | null>(null), [b, setB] = useState<number | null>(null);
  const [typing, setTyping] = useState<string | null>(null);
  const [faces, setFaces] = useState(false);
  const W = c.words, people = new Set(W.map((w) => w.sp).filter((x) => x >= 0)).size;
  useEffect(() => { setA(null); setB(null); setTyping(null); setFaces(false); }, [c.start, c.end]);
  const lo = a === null ? -1 : Math.min(a, b ?? a), hi = a === null ? -1 : Math.max(a, b ?? a);
  const some = a !== null && lo < W.length && hi < W.length;
  const allCut = some && W.slice(lo, hi + 1).every((w) => w.cut);
  const allHi = some && W.slice(lo, hi + 1).every((w) => w.hi);
  const cut = () => some && onWords(W.map((w, i) => (i >= lo && i <= hi ? { ...w, cut: !allCut } : w)));
  const commit = () => {
    if (typing === null || !some) return;
    const parts = typing.trim().split(/\s+/).filter(Boolean);
    setTyping(null);
    if (!parts.length) return;
    const old = W.slice(lo, hi + 1), s = old[0].s, e = old[old.length - 1].e, total = parts.join("").length;
    let t = s;
    // same number of words: keep the timings; otherwise split them by length
    const made = parts.length === old.length ? old.map((w, i) => ({ ...w, t: parts[i] })) : parts.map((x) => { const d = ((e - s) * x.length) / total; const w = { s: +t.toFixed(3), e: +(t + d).toFixed(3), t: x, cut: false, sp: old[0].sp, em: "", hi: old[0].hi }; t += d; return w; });
    onWords([...W.slice(0, lo), ...made, ...W.slice(hi + 1)]);
    setB(lo + made.length - 1); setA(lo);
  };
  if (!W.length) return <div className="panel"><p className="dim">Nobody speaks in this clip, so it has no subtitles. You can move the clip edges under the video.</p></div>;
  return (
    <div className="panel">
      <div className="wordbar">
        {typing !== null ? <form className="inline" onSubmit={(e) => { e.preventDefault(); commit(); }}>
          <input autoFocus aria-label="Corrected text" value={typing} onChange={(e) => setTyping(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setTyping(null)} /><button className="btn primary">Done</button></form>
          : some ? <>
            <button type="button" className="btn" onClick={() => setTyping(W.slice(lo, hi + 1).map((w) => w.t).join(" "))}><Icon n="edit" />Correct</button>
            <button type="button" className="btn" onClick={cut} title={allCut ? "Put these words back" : "Cut these words from the video"}><Icon n={allCut ? "redo" : "cut"} />{allCut ? "Put back" : "Cut"}</button>
            <button type="button" className="btn" aria-pressed={allHi} title="Color these words for as long as they are shown" onClick={() => onWords(W.map((w, i) => (i >= lo && i <= hi ? { ...w, hi: !allHi } : w)))}><Icon n="brush" />Highlight</button>
            <button type="button" className="btn" onClick={() => setFaces(true)}>{W[lo].em ? <span aria-hidden>{W[lo].em}</span> : <Icon n="smile" />}Emoji</button>
            <button type="button" className="btn" title="Cover these words with a picture or a video" onClick={() => onCover(W[lo].s, Math.min(c.end, Math.max(W[hi].e, W[lo].s + 1.5)))}><Icon n="image" />Picture</button>
            <button type="button" className="btn" title="Show your own text while these words are said" onClick={() => onNote(W[lo].s, Math.min(c.end, Math.max(W[hi].e, W[lo].s + 1.5)))}><Icon n="text" />Text</button>
            <button type="button" className="btn" title="Choose what is seen while these words are said" onClick={() => onScene(W[lo].s, Math.min(c.end, Math.max(W[hi].e, W[lo].s + 1)))}><Icon n="frame" />Framing</button>
            {people > 0 && <select aria-label="Who says it" value={W[lo].sp} onChange={(e) => onWords(W.map((w, i) => (i >= lo && i <= hi ? { ...w, sp: Number(e.target.value) } : w)))}>
              {Array.from({ length: Math.min(9, people + 1) }, (_, i) => <option key={i} value={i}>Speaker {i + 1}</option>)}</select>}
            <button type="button" className="btn quiet" disabled={lo === 0} onClick={() => onBounds(Math.max(0, W[lo].s - 0.12), c.end)}>Start here</button>
            <button type="button" className="btn quiet" disabled={hi === W.length - 1} onClick={() => onBounds(c.start, W[hi].e + 0.3)}>End here</button>
          </> : <p className="dim">Press a word to jump to it. Drag across several to correct them or cut them from the video.</p>}
      </div>
      <div className="words" onPointerUp={() => { drag.on = false; }} onPointerLeave={() => { drag.on = false; }}>
        {W.map((w, i) => (<Fragment key={i}>
          {people > 1 && w.sp >= 0 && w.sp !== W[i - 1]?.sp && <small className="who" data-who={w.sp % 3}>Speaker {w.sp + 1}</small>}
          <span role="button" tabIndex={0} className={`${w.cut ? "cut" : ""} ${w.hi ? "hi" : ""} ${covered.some((x) => w.s < x.e && w.e > x.s) ? "covered" : ""} ${i >= lo && i <= hi ? "sel" : ""} ${now >= w.s && now < (W[i + 1]?.s ?? w.e) ? "now" : ""}`}
            onPointerDown={(e) => { e.preventDefault(); const el = e.currentTarget as HTMLElement; el.focus({ preventScroll: true }); if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId); setTyping(null); if (e.shiftKey && a !== null) return setB(i); drag.on = true; drag.x = e.clientX; drag.y = e.clientY; setA(i); setB(i); onSeek(w.s); }}
            onPointerEnter={(e) => drag.on && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 5 && setB(i)} onDoubleClick={() => setTyping(w.t)}
            onKeyDown={(e) => {
              if (e.key === "Enter") { e.preventDefault(); if (i >= lo && i <= hi) setTyping(W.slice(lo, hi + 1).map((x) => x.t).join(" ")); else { setA(i); setB(i); onSeek(w.s); } }
              if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); if (some) cut(); }
            }}>{w.t}{w.em && <>{"\u2060"}<i className="em" aria-hidden>{w.em}</i></>} </span></Fragment>
        ))}
      </div>
      {faces && some && <Faces value={W[lo].em} onClose={() => setFaces(false)} onPick={(em) => { setFaces(false); onWords(W.map((w, i) => (i === lo ? { ...w, em } : w)), !!em); }} />}
    </div>
  );
}
const drag = { on: false, x: 0, y: 0 };

/** The translated sentences. A corrected one stays as it is; emptied, it goes back to the automatic translation. */
function Translated({ x, c, onLines, onSeek, onAgain }: { x: Translation; c: Clip; onLines: (l: Clip["lines"]) => void; onSeek: (t: number) => void; onAgain: () => void }) {
  const { boot } = useStore();
  const said = c.words.filter((w) => !w.cut);
  let from = 0; // the sentences come in order: each starts where the previous one ended
  return (
    <div className="panel lines">
      <h3>{boot.languages[x.to]} text</h3>
      {x.left > 0 && (x.error ? <div className="notice bad"><p>{x.error}</p><button type="button" className="btn" onClick={onAgain}>Try again</button></div>
        : <p className="dim" role="status">{x.arriving ? `Downloading the translation model, ${Math.round(x.arriving * 100)}%. Only needed once.` : "Translating"}</p>)}
      <ol>{x.lines.map((l) => {
        const key = `${x.to}:${l.text}`, first = l.text.split(" ")[0], name = l.of !== "", at = name ? -1 : said.findIndex((w, i) => i >= from && w.t.trim() === first);
        if (at >= 0) from = at + 1;
        return <li key={l.text}>
          {name || at < 0 ? <small>{l.of === "title" ? "Title" : l.of === "post" ? "Description" : l.text}</small> : <button type="button" onClick={() => onSeek(said[at].s)}>{l.text}</button>}
          <Line label={l.text} value={c.lines[key] ?? l.out} wait={!l.out && !x.error} onDone={(v) => { const { [key]: _, ...rest } = c.lines; onLines(v.trim() ? { ...rest, [key]: v.trim() } : rest); }} /></li>;
      })}</ol>
    </div>
  );
}
function Line({ label, value, wait, onDone }: { label: string; value: string; wait: boolean; onDone: (v: string) => void }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  return <textarea rows={Math.max(1, Math.ceil(v.length / 58))} aria-label={`Translation of: ${label}`} value={v} disabled={wait} onChange={(e) => setV(e.target.value.replace(/\n/g, " "))}
    onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); e.currentTarget.blur(); } }} onBlur={() => v.trim() !== value.trim() && onDone(v)} />;
}

/** All the emoji that can appear on the video. */
function Faces({ value, onPick, onClose }: { value: string; onPick: (e: string) => void; onClose: () => void }) {
  const [all, setAll] = useState<[string, string, string][]>([]), [q, setQ] = useState("");
  useEffect(() => { get<[string, string, string][]>("/emoji/index.json").then(setAll).catch(() => {}); }, []);
  const find = q.trim().toLowerCase();
  return (
    <Dialog title="Emoji for this word" onClose={onClose} foot={value ? <button type="button" className="btn" onClick={() => onPick("")}><Icon n="trash" />Remove {value}</button> : undefined}>
      <Text label="Search" value={q} onChange={setQ} placeholder="money, fire, laugh" />
      <div className="faces">{all.filter((x) => !find || x[2].includes(find)).map(([e, file, names]) => <button type="button" key={e} aria-pressed={e === value} title={names.split("|")[0]} aria-label={names.split("|")[0]} onClick={() => onPick(e)}><img src={`/emoji/${file}`} alt="" loading="lazy" /></button>)}</div>
    </Dialog>
  );
}

function Trim({ p, c, now, onSeek, onTrim, length }: { p: Project; c: Clip; now: number; onSeek: (t: number) => void; onTrim: (a: number, b: number) => void; length?: number }) {
  const dur = p.source.duration;
  const [span, setSpan] = useState<[number, number]>([c.start, c.end]);
  const [win, setWin] = useState<[number, number]>([0, 1]);
  const box = useRef<HTMLDivElement>(null), grab = useRef<0 | 1 | null>(null);
  useEffect(() => {
    setSpan([c.start, c.end]);
    const pad = Math.max(8, (c.end - c.start) * 0.35);
    setWin([Math.max(0, c.start - pad), Math.min(dur, c.end + pad)]);
  }, [c.start, c.end, dur]);
  const X = (t: number) => ((t - win[0]) / (win[1] - win[0])) * 100;
  const T = (e: React.PointerEvent) => { const b = box.current!.getBoundingClientRect(); return win[0] + ((e.clientX - b.left) / b.width) * (win[1] - win[0]); };
  const move = (k: 0 | 1, t: number): [number, number] => (k === 0 ? [Math.min(Math.max(0, t), span[1] - 1), span[1]] : [span[0], Math.max(Math.min(dur, t), span[0] + 1)]);
  const nudge = (k: 0 | 1, d: number) => { const s = move(k, span[k] + d); setSpan(s); onTrim(...s); };
  const e = p.curve?.energy ?? [];
  const i0 = Math.floor((win[0] / dur) * e.length), i1 = Math.ceil((win[1] / dur) * e.length);
  const pts = e.slice(i0, i1 + 1).map((y, i) => `${X(((i0 + i + 0.5) / e.length) * dur) * 10},${100 - y * 80}`);
  const handle = (k: 0 | 1) => (
    <button type="button" className="t-handle" role="slider" aria-label={k ? "Clip end" : "Clip start"} aria-valuenow={Math.round(span[k])} aria-valuemin={0} aria-valuemax={Math.round(dur)} aria-valuetext={clock(span[k], true)} style={{ left: `${X(span[k])}%` }}
      onPointerDown={(ev) => { grab.current = k; box.current!.setPointerCapture(ev.pointerId); ev.stopPropagation(); }}
      onKeyDown={(ev) => { const d = { ArrowLeft: -0.1, ArrowRight: 0.1 }[ev.key]; if (d) { ev.preventDefault(); nudge(k, ev.shiftKey ? d * 10 : d); } }} />
  );
  return (
    <div className="trim">
      <div className="t-box" ref={box} onPointerDown={(ev) => { if (grab.current === null) onSeek(T(ev)); }}
        onPointerMove={(ev) => { if (grab.current !== null) { const s = move(grab.current, T(ev)); setSpan(s); } }}
        onPointerCancel={() => { grab.current = null; setSpan([c.start, c.end]); }}
        onPointerUp={() => { if (grab.current !== null) { grab.current = null; onTrim(...span); } }}>
        <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden>{pts.length > 1 && <path d={`M${pts[0].split(",")[0]},100 L${pts.join(" L")} L${pts[pts.length - 1].split(",")[0]},100Z`} />}</svg>
        <span className="t-keep" style={{ left: `${X(span[0])}%`, width: `${X(span[1]) - X(span[0])}%`, "--c": `var(--${topSignal(c)})` } as React.CSSProperties} />
        <span className="t-now" style={{ left: `${Math.min(100, Math.max(0, X(now)))}%` }} />
        {handle(0)}{handle(1)}
      </div>
      <div className="t-foot"><time>{clock(span[0], true)}</time><span className="dim">{clock(span[1] - span[0], true)}{length && Math.abs(length - (c.end - c.start)) > 0.4 ? ` from the source, ${clock(length, true)} after cuts` : ""}</span><time>{clock(span[1], true)}</time></div>
    </div>
  );
}
