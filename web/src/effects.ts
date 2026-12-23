import { useEffect, useRef, useState } from "react";
import type { Preview, Recipe } from "./types";

/* The same numbers as in clipper/look.py, clipper/compose.py and clipper/framing.py: the preview must look like the finished clip. */

export type GradeValues = [number, number, number, number, number];
export const NEUTRAL: GradeValues = [1, 0, 1, 0, 0];

export function grade(k: Partial<Recipe["look"]>, first: GradeValues = NEUTRAL): GradeValues {
  const { brightness = 0, contrast = 1, saturation: s = 1, warmth = 0, tint = 0, fade = 0 } = k;
  const up = 0.16 * fade, a = (1 - up) * contrast, b = (1 - up) * (0.5 - 0.5 * contrast + brightness) + up;
  const du = -14 * warmth + 9 * tint, dv = 14 * warmth + 9 * tint, [a0, b0, s0, u0, v0] = first;
  return [a * a0, a * b0 + b, s * s0, s * u0 + du, s * v0 + dv];
}

/** The color, written as an RGB matrix for the browser filter (YUV BT.709 in the render). */
export function lookMatrix(k: Partial<Recipe["look"]>, first?: GradeValues): string | null {
  const [a, b, s, du, dv] = grade(k, first);
  if (Math.abs(a - 1) + Math.abs(b) + Math.abs(s - 1) + Math.abs(du) + Math.abs(dv) < 1e-6) return null;
  const Y = [0.2126, 0.7152, 0.0722], dr = (1.5748 * dv) / 224, db = (1.8556 * du) / 224, dg = -(Y[0] * dr + Y[2] * db) / Y[1];
  return [dr, dg, db].map((d, i) => [...Y.map((y, j) => (a - s) * y + (i === j ? s : 0)), 0, b + d].map((v) => v.toFixed(4)).join(" ")).join(" ") + " 0 0 0 1 0";
}

export const LENGTH: Record<string, number> = { flash: 0.22, zoom: 0.28, shake: 0.32, blur: 0.26, dip: 0.24 };
export interface Fx { z: number; dx: number; white: number; black: number; blur: number }
export const STILL: Fx = { z: 1, dx: 0, white: 0, black: 0, blur: 0 };
/** What a transition does `dt` seconds after it started. blur = share of the width. */
export function fxAt(kind: string, dt: number): Fx {
  const long = LENGTH[kind];
  if (!long || dt < 0 || dt >= long) return STILL;
  const p = 1 - dt / long;
  if (kind === "flash") return { ...STILL, white: 0.8 * p * p };
  if (kind === "dip") return { ...STILL, black: p };
  if (kind === "zoom") return { ...STILL, z: 1 + 0.22 * p * p };
  if (kind === "shake") return { ...STILL, z: 1 + 0.06 * p, dx: 0.022 * p * Math.sin(dt * 75) };
  return { ...STILL, blur: 0.0143 * p };
}

const SNAP = 0.35;
export function zoomAt(pl: Preview, t: number, shot: { s: number; e: number }): number {
  let z = 1;
  const x = pl.zooms.find(([a, b]) => t >= a && t < b + (pl.smooth ? SNAP : 0));
  if (x) {
    const [a, b, k] = x, p = !pl.smooth ? 1 : t < b ? Math.min(1, (t - a) / SNAP) : 1 - Math.min(1, (t - b) / SNAP);
    z = 1 + (k - 1) * p * p * (3 - 2 * p);
  }
  return pl.drift ? z * (1 + pl.drift * Math.min(1, Math.max(0, (t - shot.s) / Math.max(3, Math.min(12, shot.e - shot.s))))) : z;
}

/** Darker corners, as a gradient. */
export const vignette = (amount: number) => `radial-gradient(farthest-corner, ${Array.from({ length: 11 }, (_, i) => {
  const d = Math.max(0, (i / 10 - 0.4) / 0.6);
  return `rgba(0,0,0,${(0.78 * amount * d * d * (3 - 2 * d)).toFixed(3)}) ${i * 10}%`;
}).join(",")})`;

/** Behind a clip that does not fill the frame. null = the blurred video itself. */
export const backdrop = (f: Recipe["frame"]): React.CSSProperties | null =>
  f.background === "color" ? { background: f.background_color } : f.background === "gradient" ? { background: `linear-gradient(${f.background_color}, ${f.background_color2})` }
    : f.background === "image" ? { background: `${f.background_color} center/cover${f.background_image ? ` url(/api/library/${f.background_image})` : ""}` } : null;

// -- LUT ------------------------------------------------------------------------

export interface Lut { canvas: HTMLCanvasElement; draw: (from: HTMLCanvasElement, strength: number) => void }

function build(text: string): Lut | null {
  const n = Number(/LUT_3D_SIZE\s+(\d+)/.exec(text)?.[1]);
  const v = text.split("\n").filter((l) => /^\s*[-+.\d]/.test(l)).flatMap((l) => l.trim().split(/\s+/).slice(0, 3).map(Number));
  const canvas = document.createElement("canvas"), g = canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true });
  if (!g || !n || v.length !== n * n * n * 3) return null;
  const px = new Uint8Array(n * n * n * 4);
  for (let i = 0; i < n * n * n; i++) { for (let k = 0; k < 3; k++) px[4 * i + k] = Math.min(1, Math.max(0, v[3 * i + k])) * 255 + 0.5; px[4 * i + 3] = 255; }
  const prog = g.createProgram();
  for (const [type, src] of [
    [g.VERTEX_SHADER, "#version 300 es\nout vec2 u; void main(){ vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2); u=p; gl_Position=vec4(p*2.-1.,0,1); }"],
    [g.FRAGMENT_SHADER, "#version 300 es\nprecision highp float; precision highp sampler3D; in vec2 u; out vec4 o; uniform sampler2D img; uniform sampler3D lut; uniform float n,k;\nvoid main(){ vec4 c=texture(img,u); vec3 x=c.a>0.?c.rgb/c.a:c.rgb; o=vec4(mix(x,texture(lut,x*(n-1.)/n+.5/n).rgb,k)*c.a,c.a); }"],
  ] as const) {
    const s = g.createShader(type)!;
    g.shaderSource(s, src); g.compileShader(s); g.attachShader(prog, s);
  }
  g.linkProgram(prog);
  if (!g.getProgramParameter(prog, g.LINK_STATUS)) return null;
  g.useProgram(prog);
  const at = (name: string) => g.getUniformLocation(prog, name);
  g.uniform1i(at("img"), 0); g.uniform1i(at("lut"), 1); g.uniform1f(at("n"), n);
  g.activeTexture(g.TEXTURE1); g.bindTexture(g.TEXTURE_3D, g.createTexture());
  g.texImage3D(g.TEXTURE_3D, 0, g.RGBA8, n, n, n, 0, g.RGBA, g.UNSIGNED_BYTE, px);
  for (const w of [g.TEXTURE_WRAP_S, g.TEXTURE_WRAP_T, g.TEXTURE_WRAP_R]) g.texParameteri(g.TEXTURE_3D, w, g.CLAMP_TO_EDGE);
  for (const f of [g.TEXTURE_MIN_FILTER, g.TEXTURE_MAG_FILTER]) g.texParameteri(g.TEXTURE_3D, f, g.LINEAR);
  g.activeTexture(g.TEXTURE0); g.bindTexture(g.TEXTURE_2D, g.createTexture());
  for (const w of [g.TEXTURE_WRAP_S, g.TEXTURE_WRAP_T]) g.texParameteri(g.TEXTURE_2D, w, g.CLAMP_TO_EDGE);
  for (const f of [g.TEXTURE_MIN_FILTER, g.TEXTURE_MAG_FILTER]) g.texParameteri(g.TEXTURE_2D, f, g.LINEAR);
  g.pixelStorei(g.UNPACK_FLIP_Y_WEBGL, true); g.pixelStorei(g.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
  return {
    canvas, draw: (from, strength) => {
      if (canvas.width !== from.width || canvas.height !== from.height) { canvas.width = from.width; canvas.height = from.height; }
      g.viewport(0, 0, canvas.width, canvas.height);
      g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, g.RGBA, g.UNSIGNED_BYTE, from);
      g.uniform1f(at("k"), strength);
      g.drawArrays(g.TRIANGLES, 0, 3);
    },
  };
}

/** The LUT chosen in the recipe, ready to be drawn. `ref` = the place where its canvas goes. */
export function useLut(id: string) {
  const ref = useRef<HTMLDivElement>(null), lut = useRef<Lut | null>(null);
  const [on, setOn] = useState(false);
  useEffect(() => {
    let stop = false;
    if (id) fetch(`/api/library/${id}`).then((r) => (r.ok ? r.text() : "")).then((t) => {
      if (stop) return;
      lut.current = build(t);
      if (lut.current) ref.current?.replaceChildren(lut.current.canvas);
      setOn(!!lut.current);
    }).catch(() => {});
    return () => {
      stop = true;
      lut.current?.canvas.getContext("webgl2")?.getExtension("WEBGL_lose_context")?.loseContext();
      lut.current = null;
      ref.current?.replaceChildren();
      setOn(false);
    };
  }, [id]);
  return { ref, lut, on };
}
