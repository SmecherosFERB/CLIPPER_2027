import { clock } from "./api";
import type { Clip, Scene } from "./types";
import { Icon, Seg, Slider } from "./ui";

const KINDS: { v: Scene["layout"]; t: string }[] = [{ v: "left", t: "Left person" }, { v: "right", t: "Right person" }, { v: "split", t: "Both" }, { v: "fit", t: "Whole picture" }, { v: "manual", t: "By hand" }];
const pct = (v: number) => `${Math.round(v * 100)}%`;

export const sceneAt = (s: number, e: number): Scene => ({ s: +s.toFixed(3), e: +e.toFixed(3), layout: "right", x: 0.5, y: 0.5, zoom: 1.2 });

/** The parts of the clip where you chose the framing. */
export function Scenes({ c, now, onChange, onSeek, open, setOpen }: {
  c: Clip; now: number; onChange: (v: Scene[]) => void; onSeek: (t: number) => void; open: number; setOpen: (i: number) => void;
}) {
  const all = c.scenes, start = Math.min(Math.max(now, c.start), c.end - 0.5);
  const put = (v: Scene[], mark?: Scene) => { const s = [...v].sort((a, b) => a.s - b.s); onChange(s); setOpen(mark ? s.indexOf(mark) : -1); };
  const set = (i: number, v: Partial<Scene>) => { const x = { ...all[i], ...v }; put(all.map((y, k) => (k === i ? x : y)), x); };
  return (
    <div className="panel inserts">
      <h3>Framing by moments</h3>
      {!all.length && <p className="dim">The framing is chosen automatically. Here you decide who or what is seen in a part of the clip.</p>}
      <ol>{all.map((x, i) => {
        const on = open === i, len = x.e - x.s, name = KINDS.find((k) => k.v === x.layout)!.t;
        return (
          <li key={i} className={on ? "on" : ""}>
            <div className="insert-row">
              <button type="button" className="insert-name" aria-expanded={on} onClick={() => { setOpen(on ? -1 : i); if (!on) onSeek(x.s + 0.05); }}>
                <span><b>{name}</b><small>{x.e <= c.start || x.s >= c.end ? "Outside the clip" : `At ${clock(Math.max(0, x.s - c.start))}, for ${len.toFixed(1)} s`}</small></span></button>
              <button type="button" className="btn icon-only quiet" aria-label={`Remove framing at ${clock(Math.max(0, x.s - c.start))}`} title="Remove" onClick={() => put(all.filter((_, k) => k !== i))}><Icon n="trash" /></button>
            </div>
            {on && <div className="insert-set">
              <Seg label="Show" value={x.layout} onChange={(layout) => set(i, { layout })} options={KINDS} />
              {x.layout === "manual" && <div className="row-fields">
                <Slider label="Left to right" value={x.x} min={0} max={1} step={0.01} show={pct} onChange={(v) => set(i, { x: v })} />
                <Slider label="Top to bottom" value={x.y} min={0} max={1} step={0.01} show={pct} onChange={(v) => set(i, { y: v })} />
                <Slider label="Closer" value={x.zoom} min={1} max={3} step={0.05} show={(v) => `${v.toFixed(2)}×`} onChange={(v) => set(i, { zoom: v })} />
              </div>}
              <Slider label="Lasts" value={+len.toFixed(1)} min={0.5} max={Math.max(15, Math.ceil(c.end - x.s))} step={0.1} show={(v) => `${v.toFixed(1)} s`} onChange={(v) => set(i, { e: +(x.s + v).toFixed(3) })} />
              <button type="button" className="btn" onClick={() => set(i, { s: +start.toFixed(3), e: +(start + len).toFixed(3) })}>Start at the current moment</button>
            </div>}
          </li>
        );
      })}</ol>
      <button type="button" className="btn" disabled={all.length >= 60} onClick={() => { const x = sceneAt(start, Math.min(c.end, start + 4)); put([...all, x], x); }}><Icon n="plus" />Add at {clock(start - c.start)}</button>
    </div>
  );
}
