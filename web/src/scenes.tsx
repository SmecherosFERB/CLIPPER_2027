import { clock } from "./api";
import type { Clip, Preview, Recipe, Scene } from "./types";
import { Icon, Seg, Slider } from "./ui";

const KINDS: { v: Scene["layout"]; t: string }[] = [{ v: "left", t: "Left person" }, { v: "right", t: "Right person" }, { v: "split", t: "Both" }, { v: "fit", t: "Whole picture" }, { v: "manual", t: "By hand" }];
const pct = (v: number) => `${Math.round(v * 100)}%`;

export const sceneAt = (s: number, e: number): Scene => ({ s: +s.toFixed(3), e: +e.toFixed(3), layout: "right", x: 0.5, y: 0.5, zoom: 1.2 });

/** All the parts with x among them. Only one framing fits at a time: x takes the place of what was there. */
export const withScene = (all: Scene[], x: Scene): Scene[] => [...all.flatMap((y) => y.e <= x.s || y.s >= x.e ? [y] : [{ ...y, e: x.s }, { ...y, s: x.e }].filter((z) => z.e - z.s >= 0.1)), x].sort((a, b) => a.s - b.s);

/** Which hand-made choice applies at moment t of the source: that of a part, or that of the whole clip. */
export function handAt(c: Clip, r: Recipe, t: number): { i: number; x: number; y: number } | null {
  const i = c.scenes.findLastIndex((x) => x.s <= t && t < x.e), x = c.scenes[i];
  if (x) return x.layout === "manual" ? { i, x: x.x, y: x.y } : null;
  return r.frame.layout === "manual" ? { i: -1, x: r.frame.focus_x, y: r.frame.focus_y } : null;
}

/** The picture moves while it is dragged; the server repeats the same thing when it answers (_rect in framing.py). */
export const byHand = (plan: Preview, c: Clip, r: Recipe): Preview["shots"] => plan.shots.map((s) => {
  const hand = s.layout === "fill" ? handAt(c, r, c.start + (s.s + s.e) / 2) : null;
  if (!hand) return s;
  const [bx, by, bw, bh] = plan.box, [t, , , w, h] = s.panels[0].path[0];
  const put = (at: number, from: number, all: number, size: number) => Math.min(Math.max(from, from + at * all - size / 2), from + all - size);
  return { ...s, panels: [{ dst: s.panels[0].dst, path: [[t, put(hand.x, bx, bw, w), put(hand.y, by, bh, h), w, h]] }] };
});

/** The parts of the clip where you chose the framing. */
export function Scenes({ c, now, onChange, onSeek, open, setOpen }: {
  c: Clip; now: number; onChange: (v: Scene[]) => void; onSeek: (t: number) => void; open: number; setOpen: (i: number) => void;
}) {
  const all = c.scenes, start = Math.min(Math.max(now, c.start), c.end - 0.5);
  const put = (v: Scene[], x: Scene) => { const s = withScene(v, x); onChange(s); setOpen(s.indexOf(x)); };
  const set = (i: number, v: Partial<Scene>) => put(all.filter((_, k) => k !== i), { ...all[i], ...v });
  return (
    <div className="panel inserts">
      <h3>Framing by moments</h3>
      {!all.length && <p className="dim">The framing is chosen automatically. Here you decide who or what is seen in a part of the clip.</p>}
      <ol>{all.map((x, i) => {
        const on = open === i, len = x.e - x.s, name = KINDS.find((k) => k.v === x.layout)!.t;
        return (
          <li key={i} className={on ? "on" : ""}>
            <div className="insert-row">
              <button type="button" className="insert-name" aria-expanded={on} onClick={() => { setOpen(on ? -1 : i); if (!on) onSeek(x.s + Math.min(0.5, len / 2)); }}>
                <span><b>{name}</b><small>{x.e <= c.start || x.s >= c.end ? "Outside the clip" : `At ${clock(Math.max(0, x.s - c.start))}, for ${len.toFixed(1)} s`}</small></span></button>
              <button type="button" className="btn icon-only quiet" aria-label={`Remove framing at ${clock(Math.max(0, x.s - c.start))}`} title="Remove" onClick={() => { onChange(all.filter((_, k) => k !== i)); setOpen(-1); }}><Icon n="trash" /></button>
            </div>
            {on && <div className="insert-set">
              <Seg label="Show" value={x.layout} onChange={(layout) => set(i, { layout })} options={KINDS} />
              {x.layout === "manual" && <p className="hint">Drag the picture to choose what is seen.</p>}
              {x.layout === "manual" && <div className="row-fields">
                <Slider label="Left to right" value={x.x} min={0} max={1} step={0.01} show={pct} onChange={(v) => set(i, { x: v })} />
                <Slider label="Top to bottom" value={x.y} min={0} max={1} step={0.01} show={pct} onChange={(v) => set(i, { y: v })} />
                <Slider label="Closer" value={x.zoom} min={1} max={3} step={0.05} show={(v) => `${v.toFixed(2)}×`} onChange={(v) => set(i, { zoom: v })} />
              </div>}
              <Slider label="Lasts" value={+len.toFixed(1)} min={0.5} max={+Math.max(0.5, (all[i + 1]?.s ?? Math.max(c.end, x.s + 15)) - x.s).toFixed(1)} step={0.1} show={(v) => `${v.toFixed(1)} s`} onChange={(v) => set(i, { e: +(x.s + v).toFixed(3) })} />
              <button type="button" className="btn" onClick={() => set(i, { s: +start.toFixed(3), e: +(start + len).toFixed(3) })}>Start at the current moment</button>
            </div>}
          </li>
        );
      })}</ol>
      <button type="button" className="btn" disabled={all.length >= 60} onClick={() => { const x = sceneAt(start, Math.min(c.end, start + 4)); put(all, x); }}><Icon n="plus" />Add at {clock(start - c.start)}</button>
    </div>
  );
}
