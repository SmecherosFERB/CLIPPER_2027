export type Weights = Record<Signal, number>;
export type Signal = "hook" | "flow" | "value" | "energy" | "audience";

export interface Recipe {
  find: {
    count_mode: "auto" | "fixed"; count: number; min_len: number; max_len: number; genre: string; query: string;
    range_start: number; range_end: number; avoid: string; skip_start: number; skip_end: number; prefer: string; min_score: number; spread: number; language: string; use_llm: boolean; weights: Weights;
  };
  frame: {
    aspect: "9:16" | "4:5" | "1:1" | "16:9"; layout: string; empty: string; focus_x: number; focus_y: number; zoom: number;
    punch: number; background: string; background_color: string; cam_share: number; height: number; fps: number; trim_bars: boolean;
  };
  look: { brightness: number; contrast: number; saturation: number; warmth: number; sharpen: number };
  captions: {
    enabled: boolean; animation: string; font: string; size: number; color: string; accent: string; outline: string;
    outline_width: number; shadow: number; y: number; max_words: number; lines: number; spacing: number; uppercase: boolean; pop: boolean; keywords: boolean;
    punctuation: boolean; smart: boolean;
  };
  hook: { enabled: boolean; uppercase: boolean; seconds: number; font: string; size: number; color: string; box: string; y: number };
  cuts: { remove_silence: boolean; max_pause: number; remove_fillers: boolean; breath: number; speed: number; fade_out: number };
  audio: { normalize: boolean; loudness: number; clean: number; clarity: number; music: string; music_volume: number; duck: boolean; censor: string };
  brand: {
    logo: string; logo_size: number; logo_pos: string; logo_opacity: number; handle: string; progress: boolean;
    progress_color: string; disclosure: string;
  };
  export: { codec: string; quality: string; audio_kbps: number; name: string; srt: boolean; txt: boolean };
  auto_render: boolean;
}
export type Section = Exclude<keyof Recipe, "auto_render">;

export interface Word { s: number; e: number; t: string; cut: boolean }
export interface RenderState {
  status: "none" | "queued" | "running" | "done" | "error"; progress: number; error: string; file: string; size: number;
  duration: number; took: number; at: number;
}
export interface Clip {
  id: string; start: number; end: number; score: number; parts: Partial<Record<Signal, number>>; reasons: string[]; title: string;
  description: string; hashtags: string[]; words: Word[]; refined: boolean; manual: boolean; ai: boolean;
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
    height: number; fps: number; has_audio: boolean; language: string; heatmap: boolean; transcript: string;
  };
  recipe: Recipe; clips: Clip[]; curve: { curve: number[]; energy: number[]; heat: number[] | null } | null;
}
export type Rect = [number, number, number, number];
export interface Preview {
  duration: number; length: number; width: number; height: number; background: string; background_color: string;
  keep: [number, number][]; zooms: [number, number, number][]; box: Rect;
  shots: { s: number; e: number; layout: string; panels: { dst: Rect; path: [number, number, number, number, number][] }[] }[];
  groups: { y: number | null; words: { s: number; e: number; t: string; key: boolean }[] }[];
}
export interface Preset { id: string; name: string; builtin: boolean; recipe: Recipe }
export interface Asset { id: string; name: string; kind: "music" | "image" }
export interface Settings {
  llm_provider: "none" | "anthropic" | "openai"; llm_model: string; llm_api_key: string; llm_base_url: string; speech_quality: string;
  device: string; download_height: number; encoder: string; render_workers: number; cookies_browser: string; vocabulary: string; censor_words: string; has_key: boolean;
  env_key: boolean; has_cookies: boolean;
}
export interface Boot {
  version: string; build: string; free: number; settings: Settings; defaults: Recipe; presets: Preset[]; fonts: { name: string; file: string; line: number }[]; library: Asset[];
  ai: boolean; projects: Summary[];
}
