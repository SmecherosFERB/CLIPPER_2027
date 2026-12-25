export type Weights = Record<Signal, number>;
export type Signal = "hook" | "flow" | "value" | "energy" | "audience";

/** A line of text over the video: the title at the start, the call to action at the end. */
export interface Titled { enabled: boolean; seconds: number; font: string; size: number; color: string; box: string; y: number; style: string; entrance: string }

export interface Recipe {
  find: {
    count_mode: "auto" | "fixed"; count: number; min_len: number; max_len: number; genre: string; query: string;
    range_start: number; range_end: number; avoid: string; skip_start: number; skip_end: number; prefer: string; min_score: number; spread: number; language: string; use_llm: boolean; weights: Weights;
  };
  frame: {
    aspect: "9:16" | "4:5" | "1:1" | "16:9"; layout: string; empty: string; focus_x: number; focus_y: number; zoom: number;
    punch: number; punch_style: string; drift: number; background: string; background_color: string; background_color2: string; background_image: string;
    inset: number; radius: number; divider: number; divider_color: string; cam_share: number; cam_place: "top" | "bottom"; screen: "fill" | "whole"; cam_box: [number, number, number, number] | null; height: number; fps: number; trim_bars: boolean;
  };
  look: {
    auto: boolean; brightness: number; contrast: number; saturation: number; warmth: number; tint: number; fade: number; sharpen: number; vignette: number; grain: number;
    lut: string; lut_strength: number;
  };
  captions: {
    enabled: boolean; animation: string; font: string; size: number; color: string; accent: string; outline: string;
    outline_width: number; shadow: number; y: number; max_words: number; lines: number; spacing: number; uppercase: boolean; pop: boolean; keywords: boolean;
    punctuation: boolean; smart: boolean; translate: string; entrance: string; align: "left" | "center" | "right"; angle: number; dim: number; plate: boolean; plate_color: string; plate_opacity: number;
    emoji: boolean; emoji_size: number; emoji_pos: string; by_speaker: boolean; color2: string; color3: string;
  };
  hook: Titled & { uppercase: boolean; smart: boolean };
  end: Titled & { text: string };
  cuts: { remove_silence: boolean; max_pause: number; remove_fillers: boolean; breath: number; speed: number; transition: string; transition_gap: number; fade_in: number; fade_out: number };
  audio: { normalize: boolean; loudness: number; clean: number; cleaner: string; clarity: number; music: string; music_volume: number; music_start: number; duck: boolean; censor: string; sfx: string; sfx_volume: number };
  brand: {
    intro: string; outro: string; logo: string; logo_size: number; logo_pos: string; logo_x: number; logo_y: number; logo_opacity: number; handle: string; handle_y: number; progress: boolean;
    progress_pos: string; progress_height: number; progress_color: string; disclosure: string; wave: boolean; wave_color: string; wave_y: number; wave_width: number; wave_height: number;
  };
  export: { codec: string; quality: string; audio_kbps: number; name: string; footer: string; srt: boolean; txt: boolean; cover: boolean; also: string[] };
  auto_render: boolean;
}
export type Section = Exclude<keyof Recipe, "auto_render">;

export interface Word { s: number; e: number; t: string; cut: boolean; sp: number; em: string; hi: boolean }
export interface RenderState {
  status: "none" | "queued" | "running" | "done" | "error"; progress: number; error: string; file: string; size: number;
  duration: number; took: number; at: number; cover: boolean; also: string[];
}
export interface Clip {
  id: string; start: number; end: number; score: number; parts: Partial<Record<Signal, number>>; reasons: string[]; title: string;
  description: string; hashtags: string[]; words: Word[]; lines: Record<string, string>; inserts: Insert[]; notes: Note[]; scenes: Scene[]; post?: { title: string; description: string }; refined: boolean; manual: boolean; ai: boolean;
  overrides: Partial<Record<Section, Record<string, unknown>>>; dirty: boolean; rev: number; render: RenderState;
}
export interface Summary {
  id: string; created: number; status: "queued" | "running" | "ready" | "error" | "cancelled"; stage: string; progress: number;
  error: string; title: string; channel: string; duration: number; preview: string; clips: number; rendered: number; busy: number; best: number;
}
export interface Project {
  id: string; created: number; status: Summary["status"]; stage: string; progress: number; error: string; notes: string[];
  source: {
    kind: "url" | "file"; url: string; file: string; preview: string; title: string; channel: string; duration: number; width: number;
    height: number; fps: number; has_audio: boolean; language: string; light: boolean; heatmap: boolean; crowd: string; transcript: string; recording?: boolean;
  };
  recipe: Recipe; clips: Clip[]; curve: { curve: number[]; energy: number[]; heat: number[] | null } | null;
}
export type Rect = [number, number, number, number];
export interface Sticker { a: number; b: number; em: string; file: string; x: number; y: number; size: number }
export interface Preview {
  duration: number; length: number; width: number; height: number; background: string; background_color: string;
  wave?: number[]; keep: [number, number][]; zooms: [number, number, number][]; box: Rect; title_y: number;
  shots: { s: number; e: number; layout: string; area?: Rect; open?: boolean; seam?: number; panels: { dst: Rect; path: [number, number, number, number, number][] }[] }[];
  groups: { y: number | null; color?: string; rows?: number[]; fit?: number; words: { s: number; e: number; t: string; key: boolean; hi?: boolean }[] }[];
  smooth: boolean; drift: number; divider: number; divider_color: string; beats: number[]; auto: [number, number, number, number, number]; stickers: Sticker[];
  inserts: Shown[]; notes: { k: number; a: number; b: number }[]; title: string; translation: Translation | null;
}
/** A picture or video over a part of the clip; s and e are seconds in the source. */
export interface Insert { asset: string; s: number; e: number; style: "full" | "top" | "card"; y: number; size: number; move: boolean; skip: number }
/** A line of your own over a part of the clip. */
export interface Note { text: string; s: number; e: number; font: string; size: number; color: string; box: string; x: number; y: number; style: string; entrance: string }
/** How a part of the clip is framed. */
export interface Scene { s: number; e: number; layout: "left" | "right" | "split" | "fit" | "manual"; x: number; y: number; zoom: number }
/** The same, as it appears in the finished clip, between a and b. */
export interface Shown extends Omit<Insert, "s" | "e"> { k: number; a: number; b: number; kind: "image" | "video"; ratio: number }
export interface Translation { to: string; lines: { text: string; out: string; mine: boolean; of: "" | "title" | "post" }[]; left: number; busy?: boolean; error?: string; arriving?: number }
export interface Preset { id: string; name: string; builtin: boolean; recipe: Recipe }
export interface Asset { id: string; name: string; kind: "music" | "image" | "lut" | "video" }
export interface Font { name: string; file: string; line: number; wide: number; mine: boolean }
/** A channel or playlist whose new videos are cut on their own. */
export interface Follow { id: string; url: string; title: string; created: number; recipe: Recipe; every: number; most: number; min_minutes: number; words: string; paused: boolean; checked: number; error: string; made: number }
export interface Listed { id: string; url: string; title: string; duration: number; live: boolean; picture: string; views: number; project: string }
export interface Settings {
  llm_provider: "none" | "anthropic" | "openai"; llm_model: string; llm_api_key: string; llm_base_url: string; speech_quality: string;
  device: string; download_height: number; whole_streams: boolean; encoder: string; render_workers: number; cookies_browser: string; vocabulary: string; censor_words: string; has_key: boolean; keep_days: number; out_folder: string; webhook: string;
  env_key: boolean; has_cookies: boolean;
}
export interface Boot {
  version: string; build: string; free: number; settings: Settings; defaults: Recipe; presets: Preset[]; fonts: Font[]; library: Asset[]; languages: Record<string, string>;
  ai: boolean; projects: Summary[];
}
