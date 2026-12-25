import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { setPrefs, usePrefs } from "./prefs";
import { backdrop, fxAt, type GradeValues, lookMatrix, STILL, useLut, vignette, zoomAt } from "./effects";
import { boxOf, Inserted } from "./inserts";
import { credited, EXAMPLE } from "./credit";
import type { Change } from "./recipe";
import type { Note, Preview, Recipe, Shown, Sticker, Titled } from "./types";
import { Icon, useStore } from "./ui";

export const RATIO: Record<string, number> = { "9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1, "16:9": 16 / 9 };
type Group = Preview["groups"][number];

const Grade = ({ id, m }: { id: string; m: string | null }) => m && (
  <svg className="defs" aria-hidden><filter id={id} colorInterpolationFilters="sRGB" x="0" y="0" width="1" height="1"><feColorMatrix values={m} /></filter></svg>
);

/** Dragging a text or the logo over the picture. x, y = its center, as a share of the frame. A plain click goes to `tap`. */
const grip = (move: ((x: number, y: number) => void) | undefined, tap?: () => void) => !move ? {} : {
  "data-grip": "",
  onPointerDown: (e: React.PointerEvent<HTMLElement>) => {
    if (e.button) return;
    e.preventDefault();
    const box = e.currentTarget.closest(".overlay")!.getBoundingClientRect(), me = e.currentTarget.getBoundingClientRect();
    const dx = e.clientX - (me.left + me.width / 2), dy = e.clientY - (me.top + me.height / 2);
    let moved = false;
    const go = (x: PointerEvent) => {
      if (!moved && Math.hypot(x.clientX - e.clientX, x.clientY - e.clientY) < 4) return;
      moved = true;
      const at = [(x.clientX - dx - box.left) / box.width, (x.clientY - dy - box.top) / box.height].map((v) => (Math.abs(v - 0.5) < 0.015 ? 0.5 : Math.round(v * 200) / 200)); // sticks to the middle
      move(at[0], at[1]);
    };
    const done = () => { removeEventListener("pointermove", go); removeEventListener("pointerup", done); removeEventListener("pointercancel", done); if (!moved) tap?.(); };
    addEventListener("pointermove", go); addEventListener("pointerup", done); addEventListener("pointercancel", done);
  },
};
const within = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v));
const unit = (W: number, H: number) => Math.min(H, (W * 16) / 9) / 100;
/** The text color of whoever is speaking. */
const inkOf = (c: Recipe["captions"], sp: number) => (c.by_speaker ? [c.color, c.color2, c.color3][Math.max(0, sp) % 3] : c.color);

/** How many rows a title takes. */
function rowsOf(text: string, font: string, size: number, room: number) {
  pen.font = `${size}px "${font}"`;
  let rows = 1, used = 0;
  for (const w of text.trim().split(/\s+/)) {
    const add = pen.measureText(w).width, more = used ? used + pen.measureText(" ").width + add : add;
    if (used && more > room) { rows++; used = add; } else used = more;
  }
  return rows;
}
const pen = document.createElement("canvas").getContext("2d")!;

/** Where the closing text goes: just above the subtitles if it would cover them. The same rule as end_height in captions.py. */
function endHeight(r: Recipe, levels: number[], W: number, H: number) {
  if (!levels.length) return r.end.y;
  const u = unit(W, H), e = r.end, rows = rowsOf(e.text, e.font, e.size * u, W * 0.86 - (e.style === "box" ? (32 * u) / 19.2 : 0));
  const need = ((r.captions.lines * r.captions.size * 0.62 + rows * e.size * 0.75 + 1.4) * u) / H;
  return levels.reduce((y, at) => (Math.abs(y - at) >= need ? y : at - need > 0.06 ? at - need : at + need), e.y);
}

const RTL = /[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]/, RTL_FONT = "Rubik ExtraBold";
/** A font with the letters of a text written from right to left. Same rule as `suited` in captions.py. */
function useSuited<X extends { font: string }>(x: X, text: string): X {
  const { boot } = useStore(), change = RTL.test(text) && !boot.fonts.find((f) => f.name === x.font)?.mine;
  return change ? { ...x, font: RTL_FONT, ...("spacing" in x ? { spacing: 0 } : {}) } : x;
}

function Title({ x: asked, at, cx = 0.5, text, from, to, t, upper, W, H, move, tap }: { x: Omit<Titled, "seconds">; at?: number; cx?: number; text: string; from: number; to: number; t: number; upper?: boolean; W: number; H: number; move?: (y: number, x: number) => void; tap?: () => void }) {
  const x = useSuited(asked, text), { boot } = useStore(), u = unit(W, H), k = u / 19.2, fs = x.size * u;
  if (!x.enabled || !text.trim() || t < from || t >= to) return null;
  const dt = t - from, p = Math.min(1, dt / 0.14);
  const style: React.CSSProperties = {
    top: `${(at ?? x.y) * 100}%`, fontFamily: `"${x.font}"`, fontSize: fs, lineHeight: boot.fonts.find((f) => f.name === x.font)?.line ?? 1.5, color: x.color, textTransform: upper ? "uppercase" : "none",
    opacity: x.entrance === "none" ? 1 : Math.min(1, (to - t) / 0.16, x.entrance === "fade" ? dt / 0.22 : 1),
    transform: `translate(${(cx - 0.5) * W + (x.entrance === "slide" ? -W * (1 - Math.min(1, dt / 0.26)) : 0)}px, -50%) scale(${x.entrance === "pop" ? 0.88 + 0.12 * p : 1})`,
  };
  const pad = 16 * k;
  return (
    <div className="hooktitle" dir={RTL.test(text) ? "rtl" : undefined} style={style} {...grip(move && ((x, y) => move(within(y, 0.03, 0.95), within(x, 0, 1))), tap)}>
      {x.style === "box" ? <><span style={{ background: x.box, color: "transparent", padding: `${0.18 * fs + pad}px ${pad}px` }}>{text}</span><span className="ink" style={{ padding: `0 ${pad}px` }}>{text}</span></>
        : <span style={x.style === "outline" ? { WebkitTextStroke: `${0.22 * fs}px ${x.box}`, paintOrder: "stroke fill" } : { textShadow: `${0.06 * fs}px ${0.06 * fs}px 0 rgba(0,0,0,.57)` }}>{text}</span>}
    </div>
  );
}

function Caption({ r, g, end, t, W, H, move, tap, all }: { all?: string; r: Recipe; g: Group; end: number; t: number; W: number; H: number; move?: (y: number) => void; tap?: () => void }) {
  const { boot } = useStore(), c = useSuited(r.captions, all ?? ""), u = unit(W, H), k = u / 19.2, fs = c.size * u * (g.fit ?? 1);
  const row = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState<[number, number]>([0, 0]); // the panel hugs the longest line, which CSS cannot do on its own
  const text = g.words.map((w) => w.t).join(" ");
  useLayoutEffect(() => {
    if (!c.plate || !row.current) return;
    const all = [...row.current.querySelectorAll<HTMLElement>("b")], a = Math.min(...all.map((x) => x.parentElement!.offsetLeft)), b = Math.max(...all.map((x) => x.parentElement!.offsetLeft + x.offsetWidth));
    setWide([a, b - a]);
  }, [c.plate, text, fs, c.font, c.align, c.uppercase, c.spacing, W]);
  const active = g.words.reduce((a, w, i) => (t >= w.s ? i : a), 0), dt = t - g.words[0].s;
  const go = (s: number) => (c.pop ? Math.min(1, Math.max(0, dt / s)) : 1), e = c.entrance;
  const slip = e === "rise" ? 0.7 * fs * (1 - go(0.13)) : e === "drop" ? -0.7 * fs * (1 - go(0.13)) : 0;
  const stroke = c.outline_width * k * 2, color = g.color ?? c.color, one = c.animation;
  if (t >= end) return null;
  return (
    <div className={`cap ${g.rows ? "set" : ""}`} dir={RTL.test(text) ? "rtl" : undefined} ref={row} {...grip(move && ((_, y) => move(within(y, 0.05, 0.95))), tap)} style={{
      top: `${(g.y ?? c.y) * 100}%`, fontFamily: `"${c.font}"`, fontSize: fs, lineHeight: boot.fonts.find((f) => f.name === c.font)?.line ?? 1.5, color, letterSpacing: c.spacing * k, textAlign: c.align,
      textTransform: c.uppercase ? "uppercase" : "none", WebkitTextStroke: stroke ? `${stroke}px ${c.outline}` : undefined, textShadow: c.shadow ? `${c.shadow * k}px ${c.shadow * k}px 0 rgba(0,0,0,.45)` : "none",
      transform: `translateY(calc(-50% + ${slip}px)) rotate(${c.angle}deg) scale(${e === "pop" ? 0.82 + 0.18 * go(0.09) : 1})`, transformOrigin: `${c.align} center`,
      opacity: e === "fade" ? go(0.13) : e === "pop" ? 1 : go(0.09), filter: e === "blur" && go(0.16) < 1 ? `blur(${0.15 * fs * (1 - go(0.16))}px)` : undefined,
    }}>
      {c.plate && <s style={{ left: wide[0] - 0.32 * fs, width: wide[1] + 0.64 * fs, top: -0.32 * fs, bottom: -0.32 * fs, background: c.plate_color, opacity: c.plate_opacity }} />}
      {g.words.map((w, i) => {
        const now = i === active, s: React.CSSProperties = {};
        if ((one === "highlight" || one === "underline") && now) { s.color = c.accent; if (c.pop && i) s.fontSize = "1.08em"; if (one === "underline") s.textDecoration = "underline"; }
        else if (w.hi ? !(one === "box" && now) : c.keywords && w.key && one !== "box" && one !== "karaoke") s.color = c.accent;
        if (one === "reveal" && i > active) s.opacity = 0;
        if (!now && c.dim && ["highlight", "underline", "box", "glow"].includes(one)) s.opacity = 1 - c.dim;
        const said = within((t - w.s) / Math.max(0.01, w.e - w.s), 0, 1);
        return <Fragment key={i}>{g.rows?.includes(i) && <br />}<span style={s}>
          {one === "glow" && now && <em style={{ color: c.accent, WebkitTextStroke: `${0.2 * fs}px ${c.accent}`, filter: `blur(${0.14 * fs}px)`, textShadow: "none" }}>{w.t}</em>}
          <b>{one === "box" && now && <i style={{ zIndex: -1, background: c.accent, inset: `${-0.1 * fs}px ${-0.16 * fs}px`, borderRadius: 0.1 * fs }} />}{w.t}</b>{one === "karaoke" && said > 0 && <em style={{ color: c.accent, clipPath: `inset(-20% ${100 - said * 100}% -20% ${said < 1 ? 0 : -20}%)` }}>{w.t}</em>}{!g.rows?.includes(i + 1) && " "}</span></Fragment>;
      })}
    </div>
  );
}

const BARS = 31, TICK = 20;
/** The sound wave. Same rule as in soundwave.py: this moment in the middle, moving outwards. */
function Wave({ b, t, levels, W, H, tap, move }: { b: Recipe["brand"]; t: number; levels?: number[]; W: number; H: number; tap?: () => void; move?: (y: number) => void }) {
  const step = (b.wave_width * W) / BARS, mid = (BARS - 1) / 2;
  const level = (x: number) => {
    if (!levels) return 0.45 + 0.3 * Math.sin(x * 0.9) + 0.25 * Math.sin(x * 0.37 + 1);
    const p = within(x, 0, levels.length - 1), i = Math.floor(p), a = levels[i] ?? 0;
    return (a + ((levels[i + 1] ?? a) - a) * (p - i)) / 100;
  };
  return (
    <div style={{ position: "absolute", left: `${50 - b.wave_width * 50}%`, width: `${b.wave_width * 100}%`, top: `${b.wave_y * 100}%`, height: 0 }}>
      {Array.from({ length: BARS }, (_, i) => {
        const d = Math.abs(i - mid), h = Math.max(0.07, level(t * TICK - d * 0.8) * (1 - 0.75 * (d / (mid + 1)) ** 2)) * b.wave_height * H;
        return <i key={i} style={{ position: "absolute", left: step * (i + 0.22), width: step * 0.56, height: h, top: -h / 2, background: b.wave_color }} />;
      })}
      {move && <div style={{ position: "absolute", inset: `${(-b.wave_height * H) / 2}px 0`, cursor: "grab" }} {...grip((_, y) => move(within(y, 0.05, 0.95)), tap)} />}
    </div>
  );
}

/** Text layers with the same proportions as the render. `t` is the time in the final clip. With `set`, everything can be dragged into place. */
export function Overlay({ titleAt, wave, onPan, notes, onNote, r, title, groups, stickers, t, length, W, H, logo, set, tap, cards, onCard }: {
  titleAt?: number; wave?: number[]; onPan?: (dx: number, dy: number) => void; notes?: (Note & { k: number; a: number; b: number })[]; onNote?: (k: number, x: number, y: number) => void; cards?: Shown[]; onCard?: (k: number, y: number) => void; r: Recipe; title: string; groups: Group[]; stickers: Sticker[]; t: number; length: number; W: number; H: number; logo?: string; set?: Change; tap?: () => void;
}) {
  const u = unit(W, H), c = r.captions, b = r.brand, size = Math.min(1.7 * u);
  const gi = groups.findIndex((g, i) => t >= g.words[0].s && t < Math.min(groups[i + 1]?.words[0].s ?? length, g.words[g.words.length - 1].e + 0.35)), g = groups[gi];
  const place: React.CSSProperties = b.logo_pos === "free" ? { left: `${b.logo_x * 100}%`, top: `${b.logo_y * 100}%`, transform: "translate(-50%,-50%)" }
    : { [b.logo_pos[0] === "t" ? "top" : "bottom"]: W * 0.045, [b.logo_pos[1] === "l" ? "left" : "right"]: W * 0.045 };
  const from = Math.max(0, length - r.end.seconds), closing = r.end.enabled && r.end.text.trim() !== "" && t >= from;
  const near = closing && c.enabled ? groups.filter((g, i) => Math.min(groups[i + 1]?.words[0].s ?? length, g.words[g.words.length - 1].e + 0.35) > from).map((g) => g.y ?? c.y) : [];
  const { fade_in: fi, fade_out: fo } = r.cuts;
  const dark = Math.max(fi ? 1 - t / Math.min(fi, length / 2) : 0, fo ? 1 - (length - t) / Math.min(fo, length / 2) : 0);
  return (
    <div className="overlay" aria-hidden>
      {onPan && <div className="pan" {...grip((x, y) => onPan(x - 0.5, y - 0.5), tap)} />}
      {onCard && cards?.map((x) => x.style === "card" && t >= x.a && t < x.b && <div key={x.k} style={{ position: "absolute", ...boxOf(x, W, H) }} {...grip((_, y) => onCard(x.k, within(y, 0, 1)), tap)} />)}
      {logo && <img alt="" src={logo} draggable={false} style={{ position: "absolute", width: `${b.logo_size * 100}%`, opacity: b.logo_opacity, ...place }}
        {...grip(set && ((x, y) => set("brand", { logo_pos: "free", logo_x: within(x, 0, 1), logo_y: within(y, 0, 1) })), tap)} />}
      {c.enabled && c.emoji && !closing && stickers.filter((s) => t >= s.a && t < s.b).map((s) => {
        const p = Math.min(1, (t - s.a) / 0.24) - 1;
        return <img key={s.a} alt="" src={`/emoji/${s.file}`} style={{ position: "absolute", left: `${s.x * 100}%`, top: `${s.y * 100}%`, width: `${s.size * 100}%`, transform: `translate(-50%,-50%) scale(${1 + 2.2 * p ** 3 + 1.2 * p * p})` }} />;
      })}
      {b.wave && (!wave || wave.length > 0) && <Wave b={b} t={t} levels={wave} W={W} H={H} tap={tap} move={set && ((y) => set("brand", { wave_y: y }))} />}
      {b.progress && <div className="progressbar" style={{ background: b.progress_color, width: `${(t / Math.max(0.1, length)) * 100}%`, height: Math.max(1, (H * b.progress_height) / 100), [b.progress_pos]: 0 }} />}
      {c.enabled && g && <Caption key={gi} all={groups.map((x) => x.words.map((w) => w.t).join(" ")).join(" ")} r={r} g={g} end={length} t={t} W={W} H={H} tap={tap} move={set && ((y) => set("captions", g.y === null ? { y } : { y, smart: false }))} />}
      <Title x={r.hook} at={titleAt} text={title} from={0} to={r.hook.seconds || length + 1} t={t} upper={r.hook.uppercase} W={W} H={H} tap={tap} move={set && ((y) => set("hook", titleAt === undefined ? { y } : { y, smart: false }))} />
      <Title x={r.end} at={endHeight(r, near, W, H)} text={r.end.text} from={from} to={length + 1} t={t} W={W} H={H} tap={tap} move={set && ((y) => set("end", { y }))} />
      {notes?.map((x) => <Title key={x.k} x={{ ...x, enabled: true }} cx={x.x} text={x.text} from={x.a} to={x.b} t={t} W={W} H={H} tap={tap} move={onNote && ((y, at) => onNote(x.k, at, y))} />)}
      {b.handle.trim() && <div className="stamp" style={{ top: `${b.handle_y * 100}%`, fontSize: size }} {...grip(set && ((_, y) => set("brand", { handle_y: within(y, 0.03, 0.97) })), tap)}>{b.handle}</div>}
      {b.disclosure.trim() && t < 10 && <div className="stamp left" style={{ top: "4.5%", fontSize: size }}>{b.disclosure}</div>}
      {dark > 0 && <div className="fade" style={{ opacity: Math.min(1, dark) }} />}
    </div>
  );
}

/** What lies over the picture and under the text. */
const Film = ({ r, veil }: { r: Recipe; veil: React.Ref<HTMLDivElement> }) => <>
  {r.look.vignette > 0 && <div className="film" style={{ background: vignette(r.look.vignette) }} />}
  <div className="film" ref={veil} style={{ opacity: 0 }} />
  {r.look.grain > 0 && <div className="film grain" style={{ opacity: 0.08 + 0.4 * r.look.grain }} />}
</>;
const paintVeil = (el: HTMLElement | null, white: number, black: number) => { if (el) { el.style.background = white ? "#fff" : "#000"; el.style.opacity = String(white || black); } };

function useSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [size, set] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = ref.current!;
    const o = new ResizeObserver(() => set({ w: el.clientWidth, h: el.clientHeight }));
    o.observe(el);
    return () => o.disconnect();
  }, []);
  return [ref, size] as const;
}

const DEMO = "Nobody tells you this, but the first three seconds decide everything. If you do not hook people fast, they have already moved on.".split(" ");

function demoGroups(r: Recipe): Group[] {
  const n = r.captions.animation === "word" ? 1 : r.captions.max_words;
  let t = 0.2;
  const ws = DEMO.map((x) => {
    const s = t, e = s + 0.16 + x.length * 0.045;
    t = e + (/[.,]$/.test(x) ? 0.25 : 0.03);
    return { s, e, said: x, t: r.captions.punctuation ? x : x.replace(/[.,]$/, ""), key: x.length >= 7, end: /[.]$/.test(x) };
  });
  const out: Group[] = [];
  let cur: typeof ws = [], turn = 0;
  for (const w of ws) {
    cur.push(w);
    if (cur.length >= n || w.end) { out.push({ y: null, color: inkOf(r.captions, turn), words: cur }); cur = []; if (w.end) turn++; }
  }
  if (cur.length) out.push({ y: null, color: inkOf(r.captions, turn), words: cur });
  return out;
}

/** Emoji for the demo text, placed as in clipper/captions.py. */
function demoStickers(r: Recipe, groups: Group[], length: number, W: number, H: number, wide: number): Sticker[] {
  const c = r.captions, u = unit(W, H), fs = c.size * u, size = fs * c.emoji_size;
  const line = (W * 0.86) / (fs * Math.max(0.45, wide) * (c.uppercase ? 1 : 0.86) + (c.spacing * u) / 19.2);
  return groups.flatMap((g, i) => {
    const w = g.words.find((x) => /^(nobody|decide|fast)/i.test(x.t));
    if (!w) return [];
    const rows = Math.max(1, Math.min(c.lines, Math.ceil(g.words.reduce((a, x) => a + x.t.length + 1, 0) / Math.max(1, Math.floor(line)))));
    const far = (rows * fs * 1.2) / 2 + size * 0.56, y = (g.y ?? c.y) * H + (c.emoji_pos === "below" ? far : -far);
    const x = c.align === "left" ? W * 0.07 + size / 2 : c.align === "right" ? W * 0.93 - size / 2 : W / 2;
    const [em, file] = /^n/i.test(w.t) ? ["👀", "1f440.webp"] : /^d/i.test(w.t) ? ["🤯", "1f92f.webp"] : ["⚡", "26a1.webp"];
    return [{ a: w.s, b: Math.min(length, Math.max(groups[i + 1]?.words[0].s ?? length, w.s + 0.9)), em, file, x: x / W, y: within(y, size / 2, H - size / 2) / H, size: size / W }];
  });
}

/** Style preview on a demo frame, before any video exists. */
/** What TikTok, Reels and Shorts cover on a vertical clip: the buttons on the right, the name and description at the bottom. Approximate positions. */
const Guide = () => (
  <svg className="guide" viewBox="0 0 90 160" aria-hidden>
    <rect x="0" y="128" width="90" height="32" className="g-zone" /><rect x="74" y="72" width="16" height="56" className="g-zone" /><rect x="0" y="0" width="90" height="11" className="g-zone" />
    <rect x="30" y="5" width="13" height="1.800" rx=".9" /><rect x="47" y="5" width="13" height="1.800" rx=".9" />
    <circle cx="82" cy="79" r="4.200" /><path d="M82 96.500l-4.200-4.100a2.500 2.500 0 0 1 4.200-2.700 2.500 2.500 0 0 1 4.200 2.700z" /><path d="M78 102.500h8v5.500h-4.500l-2 2v-2H78z" /><path d="M79 115.500l6 3.200-6 3.200z" />
    <rect x="5" y="133" width="24" height="2.600" rx="1.300" /><rect x="5" y="139" width="58" height="2" rx="1" /><rect x="5" y="143.500" width="44" height="2" rx="1" />
  </svg>
);
export function GuideButton({ r }: { r: Recipe }) {
  const { guides } = usePrefs();
  if (r.frame.aspect !== "9:16") return null;
  return <button type="button" className="chip small" aria-pressed={guides} title="The buttons and text that TikTok, Reels and Shorts place over the video" onClick={() => setPrefs({ guides: !guides })}><Icon n="phone" />As in the apps</button>;
}

/** The preview beside the settings. On phones it stays small in the corner once you scroll past it, so you can see what you change. */
export function LookSide({ r, set, poster, logo }: { r: Recipe; set?: Change; poster?: string; logo?: string }) {
  const box = useRef<HTMLElement>(null);
  const [away, setAway] = useState(false);
  useEffect(() => {
    const el = box.current!;
    const o = new IntersectionObserver(([e]) => setAway(!e.isIntersecting && e.boundingClientRect.top < 0), { threshold: 0.05 });
    o.observe(el);
    return () => o.disconnect();
  }, []);
  return (
    <aside ref={box} className={`look-side a${r.frame.aspect.replace(":", "")}`}>
      <StylePreview r={r} set={set} poster={poster} logo={logo} />
      <GuideButton r={r} />
      {away && <button type="button" className="pip" aria-label="Back to the preview" onClick={() => box.current!.scrollIntoView({ block: "center", behavior: "smooth" })}><StylePreview r={r} poster={poster} logo={logo} /></button>}
    </aside>
  );
}

export function StylePreview({ r, set, poster, logo }: { r: Recipe; set?: Change; poster?: string; logo?: string }) {
  const { boot } = useStore();
  const [ref, { w, h }] = useSize();
  const [t, setT] = useState(1.1);
  const { guides } = usePrefs();
  const groups = demoGroups(r);
  const last = groups[groups.length - 1].words;
  const length = last[last.length - 1].e + 0.6 + (r.end.enabled ? r.end.seconds : 0);
  useEffect(() => {
    if (document.documentElement.hasAttribute("data-still")) return;
    let id = 0;
    const t0 = performance.now() - 1100;
    const tick = () => { setT(((performance.now() - t0) / 1000) % length); id = requestAnimationFrame(tick); };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [length]);
  const f = r.frame, a = RATIO[f.aspect];
  const gid = useId(), m = lookMatrix(r.look);
  const split = f.layout === "split", stack = f.layout === "stack", fit = f.layout === "fit", low = stack && f.cam_place === "bottom", seam = split ? 0.5 : low ? 1 - f.cam_share : f.cam_share;
  const shown = r.captions.smart && (split || stack) ? groups.map((g) => ({ ...g, y: seam })) : groups;
  const beat = groups.find((g, i) => i && groups[i - 1].color !== undefined && g.words[0].s - groups[i - 1].words[groups[i - 1].words.length - 1].e > 0.2)?.words[0].s ?? 0;
  const fx = r.cuts.transition === "none" ? STILL : fxAt(r.cuts.transition, t - beat);
  const still = fit ? backdrop(f) : null;
  const veil = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => paintVeil(veil.current, fx.white, fx.black), [fx.white, fx.black]);
  const motion = [m && `url("#${gid}")`, fx.blur && `blur(${fx.blur * w}px)`].filter(Boolean).join(" ") || undefined;
  return (
    <div className="stage" ref={ref} style={{ aspectRatio: a }}>
      <Grade id={gid} m={m} />
      {still && <div className="film" style={still} />}
      <div className={`demo ${split ? "split" : ""} ${stack ? "stack" : ""} ${fit ? "fit" : ""}`}
        style={{ filter: motion, gridTemplateRows: stack ? (low ? `1fr ${f.cam_share * 100}%` : `${f.cam_share * 100}% 1fr`) : undefined, background: still ? "none" : undefined, backgroundImage: poster && fit && !still ? `url(${poster})` : undefined } as React.CSSProperties}>
        {[...(split ? [<Person key="a" />, <Person key="b" alt />] : stack ? [<Person key="a" />, <i key="b" className={`game ${f.screen}`} />].sort(() => (low ? -1 : 1)) : [<Person key="a" />])].map((x, i) => (
          <div key={i} className={fit ? "scene" : ""} style={fit ? { margin: `0 ${f.inset * 100}%`, borderRadius: f.radius * w } : undefined}><div className="cam" style={{ transform: fx.z !== 1 || fx.dx ? `scale(${fx.z}) translateX(${-fx.dx * 100}%)` : undefined }}>{x}</div></div>))}
      </div>
      {(split || stack) && f.divider > 0 && <div className="divider" style={{ top: `${seam * 100}%`, height: Math.max(1, f.divider * h), background: f.divider_color }} />}
      <Film r={r} veil={veil} />
      {w > 0 && <Overlay r={credited(r, EXAMPLE)} title="The mistake everyone makes at the start" groups={shown} stickers={demoStickers(r, shown, length, w, h, boot.fonts.find((x) => x.name === r.captions.font)?.wide ?? 0.6)}
        t={t} length={length} W={w} H={h} logo={logo} set={set} />}
      {guides && f.aspect === "9:16" && <Guide />}
    </div>
  );
}
export const Person = ({ alt, id, matrix }: { alt?: boolean; id?: string; matrix?: string | null }) => (
  <svg viewBox="0 0 100 100" preserveAspectRatio="xMidYMax slice" className={alt ? "alt" : ""} aria-hidden>
    {matrix && <filter id={id} colorInterpolationFilters="sRGB" x="0" y="0" width="1" height="1"><feColorMatrix values={matrix} /></filter>}
    <g filter={matrix ? `url(#${id})` : undefined}>
      <rect width="100" height="100" className="p-wall" /><circle cx="78" cy="24" r="13" className="p-lamp" />
      <path d="M14 100c2-24 16-31 36-31s34 7 36 31z" className="p-body" /><rect x="42" y="54" width="16" height="20" rx="7" className="p-neck" />
      <ellipse cx="50" cy="42" rx="15" ry="19" className="p-face" /><path d="M34 40c-2-20 8-24 17-24s18 6 15 24c-3-10-9-12-16-12s-13 3-16 12z" className="p-hair" />
    </g>
  </svg>
);

/** A whole recipe in miniature: format, framing, title and text style. */
export function Mini({ r }: { r: Recipe }) {
  const c = r.captions, f = r.frame, word = c.uppercase ? "LIKE" : "Like", next = c.uppercase ? "THIS" : "this";
  const two = f.layout === "split" || f.layout === "stack", wide = f.aspect === "16:9";
  return (
    <span className="mini-frame" style={{ aspectRatio: RATIO[f.aspect], width: wide ? "100%" : undefined }} aria-hidden>
      {two ? <span className="two"><Person /><Person alt /></span> : <Person />}
      {r.hook.enabled && <i className="m-hook" style={{ background: r.hook.box }} />}
      {c.enabled && <span className="m-cap" style={{ top: `${(two && c.smart ? 0.5 : c.y) * 100}%`, fontFamily: `"${c.font}"`, color: c.color, fontSize: `${Math.min(17, 6 + c.size * 1.7) * (c.animation === "word" ? 1 : /Montserrat|Poppins|Rubik|Black/.test(c.font) ? 0.72 : 0.9)}px` }}>
        {c.animation === "word" ? <b style={{ color: c.keywords ? c.accent : undefined }}>{word}</b> : c.animation === "box" ? <><mark style={{ background: c.accent }}>{word}</mark> {next}</> : c.animation === "plain" ? <>{word} {next}</> : <><b style={{ color: c.accent }}>{word}</b> {next}</>}
      </span>}
      {r.brand.progress && <i className="m-bar" style={{ background: r.brand.progress_color }} />}
    </span>
  );
}

const at = (p: number[][], t: number) => {
  if (p.length === 1 || t <= p[0][0]) return p[0].slice(1);
  const z = p[p.length - 1];
  if (t >= z[0]) return z.slice(1);
  let i = 1;
  while (p[i][0] < t) i++;
  const a = p[i - 1], b = p[i], k = (t - a[0]) / Math.max(1e-6, b[0] - a[0]);
  return [1, 2, 3, 4].map((j) => a[j] + (b[j] - a[j]) * k);
};

export interface PlayerApi { seek: (src: number) => void; toggle: () => void }

/** Plays straight from the source with the clip's crop, cuts and text, without rendering. */
export function LivePlayer({ src, start, end, plan, r, set, title, logo, onTime, api, onCard, notes, onNote, hand, onHand }: {
  hand?: { x: number; y: number } | null; onHand?: (x: number, y: number) => void; onCard?: (k: number, y: number) => void; notes?: (Note & { k: number; a: number; b: number })[]; onNote?: (k: number, x: number, y: number) => void;
  src: string; start: number; end: number; plan: Preview | null; r: Recipe; set?: Change; title: string; logo?: string;
  onTime?: (srcTime: number, playing: boolean) => void; api?: React.RefObject<PlayerApi | null>;
}) {
  const [ref, { w, h }] = useSize();
  const video = useRef<HTMLVideoElement>(null), canvas = useRef<HTMLCanvasElement>(null);
  const [out, setOut] = useState(0);
  const { guides } = usePrefs();
  const [playing, setPlaying] = useState(false);
  const [bad, setBad] = useState(false);
  const { ref: glass, lut, on: graded } = useLut(r.look.lut), veil = useRef<HTMLDivElement>(null), film = useRef<HTMLDivElement>(null);
  const live = useRef({ plan, start, end, onTime, r });
  live.current = { plan, start, end, onTime, r };

  useEffect(() => setBad(false), [src]);

  if (api) api.current = {
    seek: (t) => { if (video.current) video.current.currentTime = Math.min(live.current.end - 0.05, Math.max(live.current.start, t)); },
    toggle: () => toggle(),
  };
  // the picture follows the pointer: moving it right shows more of what is on the left
  const view = hand && plan ? plan.shots.find((s) => (video.current?.currentTime ?? start) - start < s.e) : undefined;
  const pan = hand && onHand && view?.layout === "fill" ? (dx: number, dy: number) => {
    const [, x, y, rw, rh] = view.panels[0].path[0], [bx, by, bw, bh] = plan!.box;
    onHand(within((x + rw / 2 - dx * rw - bx) / bw, 0, 1), within((y + rh / 2 - dy * rh - by) / bh, 0, 1));
  } : undefined;
  const toggle = () => {
    const v = video.current!;
    if (!v.paused) return v.pause();
    if (v.currentTime >= end - 0.08 || v.currentTime < start - 0.05) v.currentTime = start + (plan?.keep[0]?.[0] ?? 0);
    v.play().catch(() => setBad(true));
  };
  useEffect(() => {
    const v = video.current!;
    if (v.currentTime < start || v.currentTime > end) v.currentTime = start + 0.01;
  }, [start, end]);
  useEffect(() => { if (video.current) video.current.playbackRate = r.cuts.speed; }, [r.cuts.speed]);

  useEffect(() => {
    let id = 0, prevOut = -1;
    const small = document.createElement("canvas"), dpr = Math.min(2, window.devicePixelRatio || 1);
    const draw = () => {
      id = requestAnimationFrame(draw);
      const v = video.current, c = canvas.current;
      if (!v || !c || !v.videoWidth) return;
      const { plan, start, end, onTime, r } = live.current;
      let t = v.currentTime - start;
      if (plan && !v.paused) {
        const seg = plan.keep.find(([, b]) => t < b - 0.01);
        if (!seg || v.currentTime >= end - 0.02) { v.pause(); }
        else if (t < seg[0] - 0.03) { v.currentTime = start + seg[0]; t = seg[0]; }
      } else if (!v.paused && v.currentTime >= end) v.pause();
      const W = c.width, H = c.height, x = c.getContext("2d")!, vw = v.videoWidth, vh = v.videoHeight;
      const shot = plan?.shots.find((s) => t < s.e) ?? plan?.shots[plan.shots.length - 1];
      const beat = plan?.beats.findLast((b) => b <= t + 1e-3);
      const fx = beat === undefined ? STILL : fxAt(r.cuts.transition, (t - beat) / r.cuts.speed);
      paintVeil(veil.current, fx.white, fx.black);
      film.current!.style.filter = fx.blur ? `blur(${(fx.blur * W) / dpr}px)` : "";
      if (plan && shot) {
        if (shot.layout === "fit" || shot.open) {
          if (r.frame.background !== "blur") x.clearRect(0, 0, W, H); // the backdrop lies under the canvas
          else {
            const [bx, by, bw, bh] = shot.area ?? plan.box, a = W / H, sw = Math.min(vw * bw, vh * bh * a), sh = Math.min(vh * bh, (vw * bw) / a);
            small.width = 20; small.height = Math.max(8, Math.round(20 / a));
            const y = small.getContext("2d")!;
            y.imageSmoothingQuality = "high";
            y.drawImage(v, bx * vw + (vw * bw - sw) / 2, by * vh + (vh * bh - sh) / 2, sw, sh, 0, 0, small.width, small.height);
            x.imageSmoothingQuality = "high";
            x.drawImage(small, 0, 0, W, H);
            x.fillStyle = "rgba(0,0,0,.4)"; x.fillRect(0, 0, W, H);
          }
        }
        const z = zoomAt(plan, t, shot) * fx.z, card = shot.layout === "fit" && r.frame.radius > 0;
        for (const p of shot.panels) {
          let [px, py, pw, ph] = at(p.path, t);
          px += (pw * (1 - 1 / z)) / 2; py += ph * (1 - 1 / z) * 0.42; pw /= z; ph /= z;
          px += fx.dx * pw;
          const to = [p.dst[0] * W, p.dst[1] * H, p.dst[2] * W, p.dst[3] * H] as const;
          if (card) { x.save(); x.beginPath(); x.roundRect(...to, r.frame.radius * W); x.clip(); }
          x.drawImage(v, px * vw, py * vh, pw * vw, ph * vh, ...to);
          if (card) x.restore();
        }
        if (shot.panels.length === 2 && plan.divider) {
          const hh = Math.max(1, plan.divider * H);
          x.fillStyle = plan.divider_color; x.fillRect(0, (shot.seam ?? shot.panels[1].dst[1]) * H - hh / 2, W, hh);
        }
      } else {
        const a = W / H, sw = Math.min(vw, vh * a), sh = Math.min(vh, vw / a);
        x.drawImage(v, (vw - sw) / 2, (vh - sh) / 2, sw, sh, 0, 0, W, H);
      }
      lut.current?.draw(c, r.look.lut_strength);
      let o = t;
      if (plan) {
        o = 0;
        for (const [a, b] of plan.keep) { if (t >= b) o += b - a; else { o += Math.max(0, t - a); break; } }
        o /= r.cuts.speed;
      }
      if (Math.abs(o - prevOut) > 0.02) { prevOut = o; setOut(o); onTime?.(v.currentTime, !v.paused); }
    };
    id = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(id);
  }, [lut]);

  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const gid = useId(), m = lookMatrix(r.look, r.look.auto ? plan?.auto as GradeValues : undefined), still = backdrop(r.frame);
  return (
    <div className="stage live" ref={ref} style={{ aspectRatio: RATIO[r.frame.aspect] }}>
      <Grade id={gid} m={m} />
      {still && <div className="film" style={still} />}
      <div ref={film} className="film"><div className="film" style={{ filter: m ? `url("#${gid}")` : undefined }}>
        <canvas ref={canvas} style={{ visibility: graded ? "hidden" : undefined }} width={Math.max(2, Math.round(w * dpr))} height={Math.max(2, Math.round(h * dpr))} />
        <div ref={glass} />
      </div>{w > 0 && plan && <Inserted items={plan.inserts} t={out} W={w} H={h} playing={playing} />}</div>
      <Film r={r} veil={veil} />
      {guides && r.frame.aspect === "9:16" && <Guide />}
      <video ref={video} src={src} playsInline preload="auto" onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onError={() => setBad(true)} />
      <button type="button" className={`playpad ${playing ? "on" : ""}`} onClick={toggle} aria-label={playing ? "Pause" : "Play"}>
        {!playing && <span><svg viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z" fill="currentColor" /></svg></span>}
      </button>
      {w > 0 && plan && <Overlay titleAt={r.hook.smart ? plan.title_y : undefined} wave={plan.wave ?? []} r={r} title={title} groups={plan.groups} stickers={plan.stickers} t={out} length={plan.length} W={w} H={h} logo={logo} set={set} tap={toggle} cards={plan.inserts} onCard={onCard} notes={notes} onNote={onNote} onPan={pan} />}
      {!plan && <div className="stage-note">Working out the framing</div>}
      {bad && <div className="stage-note">The browser cannot play the source yet. A compatible copy is being prepared.</div>}
    </div>
  );
}
