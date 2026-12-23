import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { setPrefs, usePrefs } from "./prefs";
import { Icon, useStore } from "./ui";
import type { Preview, Recipe } from "./types";

export const RATIO: Record<string, number> = { "9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1, "16:9": 16 / 9 };
type Group = Preview["groups"][number];

/** Same formula as the renderer (YUV BT.709), written as an RGB matrix for the browser filter. */
export function lookMatrix(k: Recipe["look"]): string | null {
  const { brightness: b, contrast: c, saturation: s, warmth } = k;
  if (b === 0 && c === 1 && s === 1 && warmth === 0) return null;
  const Y = [0.2126, 0.7152, 0.0722], w = (14 * warmth) / 224, dr = 1.5748 * w, db = -1.8556 * w, dg = -(Y[0] * dr + Y[2] * db) / Y[1];
  return [dr, dg, db].map((d, i) => [...Y.map((y, j) => (c - s) * y + (i === j ? s : 0)), 0, 0.5 - 0.5 * c + b + d].map((v) => v.toFixed(4)).join(" ")).join(" ") + " 0 0 0 1 0";
}
const Grade = ({ id, m }: { id: string; m: string | null }) => m && (
  <svg className="defs" aria-hidden><filter id={id} colorInterpolationFilters="sRGB" x="0" y="0" width="1" height="1"><feColorMatrix values={m} /></filter></svg>
);

/** Text layers with the same proportions as the render. `t` is the time in the final clip. */
export function Overlay({ r, title, groups, t, length, W, H, logo }: {
  r: Recipe; title: string; groups: Group[]; t: number; length: number; W: number; H: number; logo?: string;
}) {
  const { boot } = useStore(), line = (f: string) => boot.fonts.find((x) => x.name === f)?.line ?? 1.5; // line height as in the render
  const u = Math.min(H, (W * 16) / 9) / 100;
  const c = r.captions;
  const gi = groups.findIndex((g, i) => {
    const end = Math.min(groups[i + 1]?.words[0].s ?? length, g.words[g.words.length - 1].e + 0.35);
    return t >= g.words[0].s && t < end;
  });
  const g = groups[gi];
  const active = g ? g.words.reduce((a, w, i) => (t >= w.s ? i : a), 0) : 0;
  const k = u / 19.2;
  const stroke = c.outline_width * k * 2;
  const showHook = r.hook.enabled && title.trim() && (r.hook.seconds === 0 || t < r.hook.seconds);
  return (
    <div className="overlay" aria-hidden>
      {c.enabled && g && (
        <div key={gi} className={`cap ${c.pop ? "pop" : ""}`} style={{
          top: `${(g.y ?? c.y) * 100}%`, fontFamily: `"${c.font}"`, fontSize: c.size * u, lineHeight: line(c.font), color: c.color, letterSpacing: c.spacing * k,
          textTransform: c.uppercase ? "uppercase" : "none", WebkitTextStroke: stroke ? `${stroke}px ${c.outline}` : undefined,
          textShadow: c.shadow ? `${c.shadow * k}px ${c.shadow * k}px 0 rgba(0,0,0,.45)` : "none",
        }}>
          {g.words.map((w, i) => {
            const now = i === active, tint = c.keywords && w.key;
            const s: React.CSSProperties = {};
            if (c.animation === "highlight" && now) { s.color = c.accent; if (c.pop && i) s.fontSize = "1.08em"; }
            else if (tint) s.color = c.accent;
            if (c.animation === "reveal" && i > active) s.opacity = 0;
            return <span key={i} style={s}>{c.animation === "box" && now && <i style={{ background: c.accent, inset: `${-0.02 * c.size * u}px ${-0.18 * c.size * u}px`, borderRadius: 0.2 * c.size * u }} />}<b>{w.t}</b>{" "}</span>;
          })}
        </div>
      )}
      {showHook && (
        <div className="hooktitle" style={{ top: `${r.hook.y * 100}%`, fontFamily: `"${r.hook.font}"`, fontSize: r.hook.size * u, lineHeight: line(r.hook.font), color: r.hook.color, textTransform: r.hook.uppercase ? "uppercase" : "none" }}>
          <span style={{ background: r.hook.box, color: "transparent", padding: `${0.18 * r.hook.size * u + 16 * k}px ${16 * k}px` }}>{title}</span>
          <span className="ink" style={{ padding: `0 ${16 * k}px` }}>{title}</span>
        </div>
      )}
      {r.brand.handle.trim() && <div className="stamp" style={{ top: "92.5%", fontSize: 1.7 * u }}>{r.brand.handle}</div>}
      {r.brand.disclosure.trim() && t < 10 && <div className="stamp left" style={{ top: "4.5%", fontSize: 1.7 * u }}>{r.brand.disclosure}</div>}
      {logo && <img alt="" src={logo} style={{
        position: "absolute", width: `${r.brand.logo_size * 100}%`, opacity: r.brand.logo_opacity,
        [r.brand.logo_pos[0] === "t" ? "top" : "bottom"]: W * 0.045, [r.brand.logo_pos[1] === "l" ? "left" : "right"]: W * 0.045,
      }} />}
      {r.brand.progress && <div className="progressbar" style={{ background: r.brand.progress_color, width: `${(t / Math.max(0.1, length)) * 100}%`, height: H / 160 }} />}
      {r.cuts.fade_out > 0 && <div className="fade" style={{ opacity: Math.min(1, Math.max(0, 1 - (length - t) / Math.min(r.cuts.fade_out, length / 2))) }} />}
    </div>
  );
}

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
    return { s, e, t: r.captions.punctuation ? x : x.replace(/[.,]$/, ""), key: x.length >= 7, end: /[.]$/.test(x) };
  });
  const out: Group[] = [];
  let cur: typeof ws = [];
  for (const w of ws) {
    cur.push(w);
    if (cur.length >= n || w.end) { out.push({ y: null, words: cur }); cur = []; }
  }
  if (cur.length) out.push({ y: null, words: cur });
  return out;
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
export function LookSide({ r, poster, logo }: { r: Recipe; poster?: string; logo?: string }) {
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
      <StylePreview r={r} poster={poster} logo={logo} />
      <GuideButton r={r} />
      {away && <button type="button" className="pip" aria-label="Back to the preview" onClick={() => box.current!.scrollIntoView({ block: "center", behavior: "smooth" })}><StylePreview r={r} poster={poster} logo={logo} /></button>}
    </aside>
  );
}

export function StylePreview({ r, poster, logo }: { r: Recipe; poster?: string; logo?: string }) {
  const [ref, { w, h }] = useSize();
  const [t, setT] = useState(1.1);
  const { guides } = usePrefs();
  const groups = demoGroups(r);
  const last = groups[groups.length - 1].words;
  const length = last[last.length - 1].e + 0.6;
  useEffect(() => {
    if (document.documentElement.hasAttribute("data-still")) return;
    let id = 0;
    const t0 = performance.now() - 1100;
    const tick = () => { setT(((performance.now() - t0) / 1000) % length); id = requestAnimationFrame(tick); };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [length]);
  const a = RATIO[r.frame.aspect];
  const gid = useId(), m = lookMatrix(r.look);
  const split = r.frame.layout === "split", stack = r.frame.layout === "stack", fit = r.frame.layout === "fit";
  return (
    <div className="stage" ref={ref} style={{ aspectRatio: a }}>
      <Grade id={gid} m={m} />
      <div className={`demo ${split ? "split" : ""} ${stack ? "stack" : ""} ${fit ? "fit" : ""}`}
        style={{ filter: m ? `url("#${gid}")` : undefined, "--cam": `${r.frame.cam_share * 100}%`, "--bg": r.frame.background === "color" ? r.frame.background_color : undefined, backgroundImage: poster && fit ? `url(${poster})` : undefined } as React.CSSProperties}>
        {fit ? <div className="scene"><Person /></div> : split ? <><div><Person /></div><div><Person alt /></div></>
          : stack ? <><div><Person /></div><div className="game" /></> : <Person />}
      </div>
      {w > 0 && <Overlay r={r} title="The mistake everyone makes at the start" groups={r.captions.smart && (split || stack) ? groups.map((g) => ({ ...g, y: split ? 0.5 : r.frame.cam_share })) : groups} t={t} length={length} W={w} H={h} logo={logo} />}
      {guides && r.frame.aspect === "9:16" && <Guide />}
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
export function LivePlayer({ src, start, end, plan, r, title, logo, onTime, api }: {
  src: string; start: number; end: number; plan: Preview | null; r: Recipe; title: string; logo?: string;
  onTime?: (srcTime: number, playing: boolean) => void; api?: React.RefObject<PlayerApi | null>;
}) {
  const [ref, { w, h }] = useSize();
  const video = useRef<HTMLVideoElement>(null), canvas = useRef<HTMLCanvasElement>(null);
  const [out, setOut] = useState(0);
  const { guides } = usePrefs();
  const [playing, setPlaying] = useState(false);
  const [bad, setBad] = useState(false);
  const live = useRef({ plan, start, end, onTime, r });
  live.current = { plan, start, end, onTime, r };

  useEffect(() => setBad(false), [src]);

  if (api) api.current = {
    seek: (t) => { if (video.current) video.current.currentTime = Math.min(live.current.end - 0.05, Math.max(live.current.start, t)); },
    toggle: () => toggle(),
  };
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
    const small = document.createElement("canvas");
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
      if (plan && shot) {
        if (shot.layout === "fit") {
          if (plan.background === "color") { x.fillStyle = plan.background_color; x.fillRect(0, 0, W, H); }
          else {
            const [bx, by, bw, bh] = plan.box, a = W / H, sw = Math.min(vw * bw, vh * bh * a), sh = Math.min(vh * bh, (vw * bw) / a);
            small.width = 20; small.height = Math.max(8, Math.round(20 / a));
            const y = small.getContext("2d")!;
            y.imageSmoothingQuality = "high";
            y.drawImage(v, bx * vw + (vw * bw - sw) / 2, by * vh + (vh * bh - sh) / 2, sw, sh, 0, 0, small.width, small.height);
            x.imageSmoothingQuality = "high";
            x.drawImage(small, 0, 0, W, H);
            x.fillStyle = "rgba(0,0,0,.4)"; x.fillRect(0, 0, W, H);
          }
        }
        const z = plan.zooms.find(([a, b]) => t >= a && t < b)?.[2] ?? 1;
        for (const p of shot.panels) {
          let [px, py, pw, ph] = at(p.path, t);
          px += (pw * (1 - 1 / z)) / 2; py += ph * (1 - 1 / z) * 0.42; pw /= z; ph /= z;
          x.drawImage(v, px * vw, py * vh, pw * vw, ph * vh, p.dst[0] * W, p.dst[1] * H, p.dst[2] * W, p.dst[3] * H);
        }
      } else {
        const a = W / H, sw = Math.min(vw, vh * a), sh = Math.min(vh, vw / a);
        x.drawImage(v, (vw - sw) / 2, (vh - sh) / 2, sw, sh, 0, 0, W, H);
      }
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
  }, []);

  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const gid = useId(), m = lookMatrix(r.look);
  return (
    <div className="stage live" ref={ref} style={{ aspectRatio: RATIO[r.frame.aspect] }}>
      <Grade id={gid} m={m} />
      <canvas ref={canvas} style={{ filter: m ? `url("#${gid}")` : undefined }} width={Math.max(2, Math.round(w * dpr))} height={Math.max(2, Math.round(h * dpr))} />
      {w > 0 && plan && <Overlay r={r} title={title} groups={plan.groups} t={out} length={plan.length} W={w} H={h} logo={logo} />}
      {guides && r.frame.aspect === "9:16" && <Guide />}
      <video ref={video} src={src} playsInline preload="auto" onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onError={() => setBad(true)} />
      <button type="button" className={`playpad ${playing ? "on" : ""}`} onClick={toggle} aria-label={playing ? "Pause" : "Play"}>
        {!playing && <span><svg viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z" fill="currentColor" /></svg></span>}
      </button>
      {!plan && <div className="stage-note">Working out the framing</div>}
      {bad && <div className="stage-note">The browser cannot play the source yet. A compatible copy is being prepared.</div>}
    </div>
  );
}
