import { useEffect, useRef, useState } from "react";
import { clock, upload } from "./api";
import type { Asset, Clip, Insert, Shown } from "./types";
import { Dialog, Icon, Seg, Slider, Toggle, useStore } from "./ui";

const GROW = 0.08, FADE = 0.16; // as in clipper/inserts.py

/** Where an inserted picture stands, in pixels. The same rule as box() in inserts.py. */
export function boxOf(x: Shown, W: number, H: number) {
  if (x.style !== "card") return { left: 0, top: 0, width: W, height: x.style === "full" ? H : H / 2 };
  const width = Math.min(x.size * W, 0.7 * H * x.ratio), height = width / x.ratio;
  return { left: (W - width) / 2, top: Math.min(Math.max(0, x.y * H - height / 2), H - height), width, height };
}

/** The inserted pictures and videos at moment t of the finished clip. */
export function Inserted({ items, t, W, H, playing }: { items: Shown[]; t: number; W: number; H: number; playing: boolean }) {
  return <>{items.map((x) => {
    if (t < x.a - 1 || t >= x.b) return null; // one second ahead, so a video has time to load
    const on = t >= x.a, k = (t - x.a) / (x.b - x.a), src = `/api/library/${x.asset}/view`;
    const opacity = !on ? 0 : x.style === "card" ? Math.max(0, Math.min(1, (t - x.a) / FADE, (x.b - t) / FADE)) : 1;
    return (
      <div key={`${x.asset}${x.k}`} className="insert" style={{ ...boxOf(x, W, H), opacity, borderRadius: x.style === "card" ? 0.03 * W : 0, background: x.style === "card" ? undefined : "#000" }}>
        {x.kind === "video" ? <Reel src={src} at={x.skip + Math.max(0, t - x.a)} playing={playing && on} />
          : <img alt="" src={src} style={{ transform: x.move && x.style !== "card" && on ? `scale(${1 + GROW * k})` : undefined }} />}
      </div>
    );
  })}</>;
}
function Reel({ src, at, playing }: { src: string; at: number; playing: boolean }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const v = ref.current!;
    if (playing && v.paused) v.play().catch(() => {});
    if (!playing && !v.paused) v.pause();
    if (Math.abs(v.currentTime - at) > (playing ? 0.25 : 0.03)) v.currentTime = at;
  }, [at, playing]);
  return <video ref={ref} src={src} muted playsInline preload="auto" />;
}

const Thumb = ({ a }: { a: Asset }) => (a.kind === "video" ? <video src={`/api/library/${a.id}/view#t=0.5`} muted playsInline preload="metadata" /> : <img alt="" src={`/api/library/${a.id}`} loading="lazy" />);

/** The list under the transcript: what covers the picture and when. */
export function Inserts({ c, now, onChange, onSeek, adding, setAdding }: {
  c: Clip; now: number; onChange: (v: Insert[]) => void; onSeek: (t: number) => void; adding: [number, number] | null; setAdding: (v: [number, number] | null) => void;
}) {
  const { boot } = useStore(), [open, setOpen] = useState(-1);
  const all = c.inserts, put = (v: Insert[], mark?: Insert) => { const s = [...v].sort((a, b) => a.s - b.s); onChange(s); setOpen(mark ? s.indexOf(mark) : -1); };
  const set = (i: number, v: Partial<Insert>) => { const x = { ...all[i], ...v }; put(all.map((y, k) => (k === i ? x : y)), x); };
  const start = Math.min(Math.max(now, c.start), c.end - 0.5);
  return (
    <div className="panel inserts">
      <h3>Pictures and videos over the clip</h3>
      {!all.length && <p className="dim">Show what is being talked about. The voice and the subtitles continue over it.</p>}
      <ol>{all.map((x, i) => {
        const a = boot.library.find((y) => y.id === x.asset), on = open === i, name = a?.name ?? "Deleted from the library", from = Math.max(0, x.s - c.start), len = x.e - x.s;
        return (
          <li key={i} className={on ? "on" : ""}>
            <div className="insert-row">
              <button type="button" className="insert-name" aria-expanded={on} onClick={() => { setOpen(on ? -1 : i); if (!on) onSeek(x.s + FADE + 0.05); }}>
                <span className="thumb">{a && <Thumb a={a} />}</span><span><b>{name}</b><small>{x.e <= c.start || x.s >= c.end ? "Outside the clip" : `At ${clock(from)}, for ${len.toFixed(1)} s`}</small></span></button>
              <button type="button" className="btn icon-only quiet" aria-label={`Remove ${name}`} title="Remove" onClick={() => put(all.filter((_, k) => k !== i))}><Icon n="trash" /></button>
            </div>
            {on && <div className="insert-set">
              <Seg label="Covers" value={x.style} onChange={(style) => set(i, { style })} options={[{ v: "full", t: "Whole frame" }, { v: "top", t: "Upper half" }, { v: "card", t: "Card" }]} />
              <div className="row-fields">
                <Slider label="Shown for" value={+len.toFixed(1)} min={0.5} max={Math.max(15, Math.ceil(len))} step={0.1} show={(v) => `${v.toFixed(1)} s`} onChange={(v) => set(i, { e: +(x.s + v).toFixed(3) })} />
                {a?.kind === "video" && <Slider label="Skip from its start" value={x.skip} min={0} max={60} step={0.5} show={(v) => `${v.toFixed(1)} s`} onChange={(skip) => set(i, { skip })} />}
                {x.style === "card" && <><Slider label="Size" value={x.size} min={0.2} max={1} step={0.01} show={(v) => `${Math.round(v * 100)}%`} onChange={(size) => set(i, { size })} />
                  <Slider label="Height on screen" value={x.y} min={0} max={1} step={0.005} show={(v) => `${Math.round(v * 100)}%`} onChange={(y) => set(i, { y })} /></>}
              </div>
              {a?.kind === "image" && x.style !== "card" && <Toggle label="Slowly comes closer" value={x.move} onChange={(move) => set(i, { move })} />}
              <button type="button" className="btn" onClick={() => set(i, { s: +start.toFixed(3), e: +(start + len).toFixed(3) })}>Start at the current moment</button>
            </div>}
          </li>
        );
      })}</ol>
      <button type="button" className="btn" disabled={all.length >= 60} onClick={() => setAdding([start, Math.min(c.end, start + 3)])}><Icon n="plus" />Add at {clock(start - c.start)}</button>
      {adding && <Shelf onClose={() => setAdding(null)} onPick={(asset) => { const x: Insert = { asset, s: +adding[0].toFixed(3), e: +adding[1].toFixed(3), style: "full", y: 0.3, size: 0.84, move: true, skip: 0 }; setAdding(null); put([...all, x], x); onSeek(x.s + FADE + 0.05); }} />}
    </div>
  );
}

function Shelf({ onPick, onClose }: { onPick: (id: string) => void; onClose: () => void }) {
  const { boot, setBoot, toast } = useStore(), file = useRef<HTMLInputElement>(null), [busy, setBusy] = useState<number | null>(null);
  const items = boot.library.filter((a) => a.kind === "image" || a.kind === "video");
  const add = async (f?: File) => {
    if (!f) return;
    setBusy(0);
    try {
      const d = new FormData();
      d.append("file", f);
      const x = await upload<{ id: string; library: Asset[] }>("/api/library", d, setBusy);
      setBoot((b) => ({ ...b, library: x.library }));
      onPick(x.id);
    } catch (e) { toast((e as Error).message, true); setBusy(null); }
  };
  return (
    <Dialog title="Choose a picture or a video" onClose={onClose} foot={<button type="button" className="btn primary" disabled={busy !== null} onClick={() => file.current!.click()}><Icon n="up" />{busy === null ? "Upload a new one" : `Uploading ${Math.round(busy * 100)}%`}</button>}>
      {items.length ? <div className="shelf">{items.map((a) => <button type="button" key={a.id} onClick={() => onPick(a.id)}><span className="thumb"><Thumb a={a} /></span><small>{a.name}</small></button>)}</div>
        : <p className="dim">Your library is empty. Upload a picture (PNG, JPG, WebP) or a video of up to 10 minutes; it stays available for all clips.</p>}
      <input ref={file} type="file" hidden accept="image/png,image/jpeg,image/webp,video/*" onChange={(e) => { add(e.target.files?.[0]); e.target.value = ""; }} />
    </Dialog>
  );
}
