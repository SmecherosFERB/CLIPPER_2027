import { type PointerEvent, useRef, useState } from "react";
import type { Rect } from "./types";
import { Dialog, Icon } from "./ui";

/** Where to take a picture from: the source video and a moment in it. */
export interface Film { src: string; t: number }

const clamp = (v: number) => Math.min(1, Math.max(0, v));
const whole = (r: Rect) => r[2] >= 0.03 && r[3] >= 0.03;

/** The place of the streamer's camera: found automatically, or marked by dragging over a frame of the video. */
export function CameraMark({ film, value, onChange }: { film?: Film; value: Rect | null; onChange: (v: Rect | null) => void }) {
  const [open, setOpen] = useState(false);
  if (!film && !value) return null;
  return (
    <div className="field">
      <span className="label">Place of the camera in the video</span>
      <div className="chips">
        {film && <button type="button" className="btn" onClick={() => setOpen(true)}><Icon n="frame" />{value ? "Mark it again" : "Mark it yourself"}</button>}
        {value && <button type="button" className="btn quiet" onClick={() => onChange(null)}><Icon n="undo" />Find it automatically</button>}
      </div>
      <small className="hint">{value ? "Marked by hand." : "Found automatically. Mark it only if the wrong part is shown as the camera."}</small>
      {open && film && <Mark film={film} value={value} onClose={() => setOpen(false)} onDone={(v) => { setOpen(false); onChange(v); }} />}
    </div>
  );
}

function Mark({ film, value, onClose, onDone }: { film: Film; value: Rect | null; onClose: () => void; onDone: (v: Rect) => void }) {
  const [r, setR] = useState<Rect | null>(value), from = useRef<[number, number] | null>(null);
  const at = (e: PointerEvent<HTMLElement>): [number, number] => {
    const b = e.currentTarget.getBoundingClientRect();
    return [clamp((e.clientX - b.left) / b.width), clamp((e.clientY - b.top) / b.height)];
  };
  const down = (e: PointerEvent<HTMLDivElement>) => { e.currentTarget.setPointerCapture(e.pointerId); from.current = at(e); };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (!from.current) return;
    const [x, y] = at(e), [a, b] = from.current;
    setR([Math.min(a, x), Math.min(b, y), Math.abs(x - a), Math.abs(y - b)].map((v) => +v.toFixed(4)) as Rect);
  };
  const ok = r && whole(r);
  return (
    <Dialog title="Mark the camera" onClose={onClose} foot={<><p className="dim">{ok ? "Drag again to correct it." : "Drag over the picture, from one corner of the camera to the other."}</p>
      <button type="button" className="btn primary" disabled={!ok} onClick={() => r && onDone(r)}>Use this place</button></>}>
      <div className="marker" onPointerDown={down} onPointerMove={move} onPointerUp={() => { from.current = null; }} onPointerCancel={() => { from.current = null; }}>
        <video src={`${film.src}#t=${film.t.toFixed(2)}`} preload="auto" muted playsInline />
        {r && <i style={{ left: `${r[0] * 100}%`, top: `${r[1] * 100}%`, width: `${r[2] * 100}%`, height: `${r[3] * 100}%` }} />}
      </div>
    </Dialog>
  );
}
