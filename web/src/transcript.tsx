import { useEffect, useMemo, useRef, useState } from "react";
import { clock, get } from "./api";
import type { Project } from "./types";
import { Icon, useStore } from "./ui";

type Row = [number, number, string];
const plain = (t: string) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

/** The text with the searched words marked. Accents and capitals do not matter. */
function Marked({ text, find }: { text: string; find: string }) {
  if (!find) return <>{text}</>;
  const flat = [...text].map((c) => plain(c)), all = flat.join("");
  const at: number[] = []; // position in the plain text -> letter
  flat.forEach((x, i) => { for (let k = 0; k < x.length; k++) at.push(i); });
  const out: React.ReactNode[] = [], letters = [...text];
  let last = 0;
  for (let i = all.indexOf(find); i >= 0; i = all.indexOf(find, i + find.length)) {
    const a = at[i], b = at[i + find.length - 1] + 1;
    out.push(letters.slice(last, a).join(""), <mark key={i}>{letters.slice(a, b).join("")}</mark>);
    last = b;
  }
  return <>{out}{letters.slice(last).join("")}</>;
}

/** Everything said in the video: search it, listen to it, and make a clip out of any part. */
export function Transcript({ p, onAdd }: { p: Project; onAdd: (a: number, b: number) => Promise<unknown> }) {
  const { toast } = useStore();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [none, setNone] = useState("");
  const [q, setQ] = useState("");
  const [close, setClose] = useState<{ q: string; found: number[]; why?: string } | null>(null);
  const [part, setPart] = useState<[number, number] | null>(null);
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(-1);
  const [on, setOn] = useState(false);
  const v = useRef<HTMLVideoElement>(null), list = useRef<HTMLDivElement>(null), until = useRef(0);
  const find = plain(q.trim());
  const show = open || !!find;
  useEffect(() => { if (show && !rows && !none) get<{ rows: Row[] }>(`/api/projects/${p.id}/transcript`).then((x) => setRows(x.rows)).catch((e) => setNone(e.message)); }, [show, rows, none, p.id]);
  useEffect(() => {
    if (find.length < 3 || !rows) return;
    let gone = false;
    const t = setTimeout(() => get<{ found: number[] }>(`/api/projects/${p.id}/similar?q=${encodeURIComponent(q.trim())}`).then((x) => !gone && setClose({ q: find, found: x.found })).catch((e) => !gone && setClose({ q: find, found: [], why: e.message })), 450);
    return () => { gone = true; clearTimeout(t); };
  }, [find, rows, p.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const exact = useMemo(() => (rows && find ? rows.flatMap((r, i) => (plain(r[2]).includes(find) ? [i] : [])) : []), [rows, find]);
  const near = close?.q === find ? close.found.filter((i) => !exact.includes(i)) : null;
  const range: [number, number] | null = part && rows ? [Math.max(0, rows[part[0]][0] - 0.1), Math.min(p.source.duration, rows[part[1]][1] + 0.25)] : null;
  const long = range ? range[1] - range[0] : 0;

  const play = (a: number, b: number) => { const x = v.current; if (!x) return; until.current = b; x.currentTime = a; x.play().catch(() => toast("The video could not be played.", true)); };
  const choose = (i: number) => setPart((x) => (!x ? [i, i] : x[0] === i && x[1] === i ? null : i < x[0] ? [i, x[1]] : i > x[1] ? [x[0], i] : [i, i]));
  /** From the results to the place in the whole text. */
  const goTo = (i: number) => {
    setQ(""); setOpen(true); setPart([i, i]);
    requestAnimationFrame(() => requestAnimationFrame(() => list.current?.querySelector(`[data-i="${i}"]`)?.scrollIntoView({ block: "center" })));
  };
  const line = (i: number, result = false) => {
    const [a, b, t] = rows![i], inClip = p.clips.some((c) => c.start - 0.2 <= a && b <= c.end + 0.2), chosen = !!part && i >= part[0] && i <= part[1];
    return (
      <div key={i} data-i={i} className={`said ${inClip ? "used" : ""} ${chosen && !result ? "sel" : ""} ${i === now ? "now" : ""}`}>
        <button type="button" className="when" onClick={() => play(a, result ? b + 0.25 : p.source.duration)} aria-label={`Play from ${clock(a)}`}>{clock(a)}</button>
        <button type="button" className="what" aria-pressed={result ? undefined : chosen} onClick={() => (result ? goTo(i) : choose(i))}><Marked text={t} find={find} /></button>
      </div>
    );
  };
  return (
    <section className="transcript" aria-label="Transcript">
      <div className="t-head">
        <label className="t-find"><Icon n="search" /><input type="text" value={q} placeholder="Search in what is said" aria-label="Search in what is said" onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") setQ(""); }} />
          {q && <button type="button" className="btn icon-only quiet" aria-label="Clear the search" onClick={() => setQ("")}><Icon n="close" /></button>}</label>
        <button type="button" className="btn" aria-expanded={show} onClick={() => { setOpen(!show); setQ(""); if (show) { v.current?.pause(); setPart(null); } }}><Icon n="text" />{show ? "Hide transcript" : "Transcript"}</button>
      </div>
      {show && none && <p className="dim">{none}</p>}
      {show && rows && (
        <div className="t-body">
          <div className="t-side">
            <video ref={v} src={`/api/projects/${p.id}/source${p.source.preview ? "?p=1" : ""}`} poster={`/api/projects/${p.id}/poster`} preload="none" playsInline controls onPlay={() => setOn(true)} onPause={() => setOn(false)}
              onTimeUpdate={(e) => { const t = e.currentTarget.currentTime; if (until.current && t >= until.current && !e.currentTarget.paused) { until.current = 0; e.currentTarget.pause(); } setNow(rows.findIndex((r) => t >= r[0] - 0.05 && t < r[1] + 0.3)); }} />
            <p className="dim">Download as <a href={`/api/projects/${p.id}/transcript?form=txt`} download>text</a> or <a href={`/api/projects/${p.id}/transcript?form=srt`} download>subtitles (SRT)</a>.</p>
          </div>
          <div className="t-list" ref={list} tabIndex={-1}>
            {find ? <>
              {exact.length > 0 && <h3>{exact.length === 1 ? "1 match" : `${exact.length} matches`}</h3>}
              {exact.slice(0, 200).map((i) => line(i, true))}
              {find.length > 2 && (near === null ? <p className="dim" role="status">Looking for similar ideas</p> : near.length > 0 ? <><h3>Similar in meaning</h3>{near.map((i) => line(i, true))}</> : (close?.why || !exact.length) && <p className="dim">{close?.why ?? "Nothing like this is said in the video."}</p>)}
            </> : rows.map((_, i) => line(i))}
          </div>
          {!find && <div className="t-foot">{range ? <>
            <b>{clock(range[0])} – {clock(range[1])}</b><span className="dim">{long < 60 ? `${Math.round(long)} s` : clock(long)}{long < 2 ? ", too short: add another sentence" : long > 900 ? ", at most 15 minutes" : ""}</span>
            <button type="button" className="btn" onClick={() => (on ? v.current!.pause() : play(...range))}><Icon n={on ? "pause" : "play"} />{on ? "Pause" : "Play"}</button>
            <button type="button" className="btn quiet" onClick={() => setPart(null)}>Clear</button>
            <button type="button" className="btn primary" disabled={busy || long < 2 || long > 900} onClick={async () => { setBusy(true); await onAdd(...range); setBusy(false); }}>{busy ? "Preparing" : "Make a clip"}</button>
          </> : <span className="dim">Choose the first and the last sentence to make a clip out of them. The marked ones are already in a clip.</span>}</div>}
        </div>
      )}
    </section>
  );
}
