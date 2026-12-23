import { clock } from "./api";
import { TitleFields } from "./recipe";
import type { Clip, Note } from "./types";
import { Icon, Slider, Text } from "./ui";

const FIRST = { font: "Montserrat ExtraBold", size: 3, color: "#111111", box: "#FFD23F", x: 0.5, y: 0.32, style: "box", entrance: "pop" }; // as Note in clipper/models.py

/** A new text looks like the previous one. */
export const noteAt = (all: Note[], s: number, e: number): Note => ({ ...FIRST, ...all.findLast((x) => x.s <= s) ?? all[0], text: "Your text", s: +s.toFixed(3), e: +e.toFixed(3) });

/** The list under the transcript: your own texts, each at its moment. */
export function Notes({ c, now, onChange, onSeek, open, setOpen }: {
  c: Clip; now: number; onChange: (v: Note[]) => void; onSeek: (t: number) => void; open: number; setOpen: (i: number) => void;
}) {
  const all = c.notes, start = Math.min(Math.max(now, c.start), c.end - 0.5);
  const put = (v: Note[], mark?: Note) => { const s = [...v].sort((a, b) => a.s - b.s); onChange(s); setOpen(mark ? s.indexOf(mark) : -1); };
  const set = (i: number, v: Partial<Note>) => { const x = { ...all[i], ...v }; put(all.map((y, k) => (k === i ? x : y)), x); };
  return (
    <div className="panel inserts">
      <h3>Your own texts</h3>
      {!all.length && <p className="dim">A name, a number or a comment, shown exactly when you need it.</p>}
      <ol>{all.map((x, i) => {
        const on = open === i, len = x.e - x.s, name = x.text.trim() || "Empty text";
        return (
          <li key={i} className={on ? "on" : ""}>
            <div className="insert-row">
              <button type="button" className="insert-name" aria-expanded={on} onClick={() => { setOpen(on ? -1 : i); if (!on) onSeek(x.s + 0.35); }}>
                <span><b>{name}</b><small>{x.e <= c.start || x.s >= c.end ? "Outside the clip" : `At ${clock(Math.max(0, x.s - c.start))}, for ${len.toFixed(1)} s`}</small></span></button>
              <button type="button" className="btn icon-only quiet" aria-label={`Remove ${name}`} title="Remove" onClick={() => put(all.filter((_, k) => k !== i))}><Icon n="trash" /></button>
            </div>
            {on && <div className="insert-set">
              <Text label="Text" value={x.text} onChange={(v) => set(i, { text: v.slice(0, 200) })} hint="Drag it on the video to move it." />
              <Slider label="Shown for" value={+len.toFixed(1)} min={0.5} max={Math.max(15, Math.ceil(len))} step={0.1} show={(v) => `${v.toFixed(1)} s`} onChange={(v) => set(i, { e: +(x.s + v).toFixed(3) })} />
              <TitleFields x={x} change={(v) => set(i, v)} />
              <button type="button" className="btn" onClick={() => set(i, { s: +start.toFixed(3), e: +(start + len).toFixed(3) })}>Start at the current moment</button>
            </div>}
          </li>
        );
      })}</ol>
      <button type="button" className="btn" disabled={all.length >= 60} onClick={() => { const x = noteAt(all, start, Math.min(c.end, start + 3)); put([...all, x], x); onSeek(x.s + 0.35); }}><Icon n="plus" />Add at {clock(start - c.start)}</button>
    </div>
  );
}
