import type { Project, Recipe } from "./types";

type From = Pick<Project["source"], "channel" | "title" | "url">;
/** {channel}, {video} and {link} in a text. The same rule as fill in models.py: a line that names something unknown is left out. */
export const fill = (text: string, src: From) => {
  const known: Record<string, string> = { channel: src.channel.trim(), video: src.title.trim(), link: src.url }, name = /\{(channel|video|link)\}/g;
  return text.split("\n").filter((t) => [...t.matchAll(name)].every((m) => known[m[1]!])).map((t) => t.replace(name, (_, k) => known[k]!)).join("\n");
};
export const credited = (r: Recipe, src: From): Recipe => ({ ...r, brand: { ...r.brand, handle: fill(r.brand.handle, src) }, end: { ...r.end, text: fill(r.end.text, src) } });
/** What is copied for a post. The same order as caption_text in deliver.py. */
export const postText = (r: Recipe, src: From, title: string, description: string, tags: string) => [r.brand.disclosure.trim(), title, description, fill(r.export.footer, src).trim(), tags.trim()].filter(Boolean).join("\n\n");
/** For the places where no video is open. */
export const EXAMPLE: From = { channel: "Channel name", title: "Video name", url: "https://" };
