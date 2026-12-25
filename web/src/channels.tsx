import { useEffect, useMemo, useState } from "react";
import { clock, del, get, patch, post } from "./api";
import { lastRecipe } from "./draft";
import type { Follow, Listed, Recipe, Summary } from "./types";
import { Danger, Dialog, Icon, Pick, Text, Toggle, useStore } from "./ui";

const EVERY = [1, 3, 6, 12, 24, 168].map((h) => ({ v: String(h), t: h === 1 ? "Every hour" : h === 24 ? "Once a day" : h === 168 ? "Once a week" : `Every ${h} hours` }));
const MOST = [1, 2, 3, 5, 10].map((n) => ({ v: String(n), t: n === 1 ? "1 video" : `${n} videos` }));
const LONG = [0, 3, 10, 20, 40, 60].map((m) => ({ v: String(m), t: m ? `Over ${m} minutes` : "Any length" }));
type Rules = Pick<Follow, "every" | "most" | "min_minutes" | "words">;
const plain = (t: string) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

function RulesForm({ v, set }: { v: Rules; set: (x: Partial<Rules>) => void }) {
  const withOwn = (list: { v: string; t: string }[], now: number, t: string) => (list.some((x) => x.v === String(now)) ? list : [...list, { v: String(now), t }]);
  return (
    <div className="rules">
      <Pick label="Look for new videos" value={String(v.every)} onChange={(x) => set({ every: +x })} options={withOwn(EVERY, v.every, `Every ${v.every} hours`)} />
      <Pick label="At most, each time" value={String(v.most)} onChange={(x) => set({ most: +x })} options={withOwn(MOST, v.most, `${v.most} videos`)} />
      <Pick label="Only videos" value={String(v.min_minutes)} onChange={(x) => set({ min_minutes: +x })} options={withOwn(LONG, v.min_minutes, `Over ${v.min_minutes} minutes`)} />
      <Text label="Only titles with" value={v.words} placeholder="Any title" hint="Separate several with commas." onChange={(words) => set({ words })} />
    </div>
  );
}

/** Choosing videos from a channel or playlist. */
export function Picker({ url, recipe, onClose }: { url: string; recipe: Recipe; onClose: () => void }) {
  const { toast } = useStore();
  const [d, setD] = useState<{ title: string; url: string; videos: Listed[]; follow: string; shelves: { name: string; url: string }[] } | null>(null);
  const [shelf, setShelf] = useState("");  // the address of the part of the channel being read
  const [fail, setFail] = useState("");
  const [on, setOn] = useState<Set<string>>(new Set());
  const [q, setQ] = useState(""), [busy, setBusy] = useState(false);
  const [follow, setFollow] = useState(false);
  const [rules, setRules] = useState<Rules>({ every: 6, most: 2, min_minutes: 3, words: "" });
  const load = () => { setFail(""); post<NonNullable<typeof d>>("/api/listing", { url }).then(setD).catch((e) => setFail(e.message)); };
  useEffect(load, [url]);
  const turn = async (to: string) => {
    setShelf(to); setOn(new Set()); setFail("");
    const viewers = to.includes("/clips?");
    setRules((r) => ({ ...r, min_minutes: viewers || to.endsWith("/shorts") ? 0 : 3, every: viewers ? 24 : 6, most: viewers ? 5 : 2 }));
    try { const r = await post<NonNullable<typeof d>>("/api/listing", { url: to, shelf: true }); setD((x) => ({ ...r, title: r.title || x?.title || "" })); } catch (e) { toast((e as Error).message, true); }
    setShelf("");
  };
  const shown = useMemo(() => d?.videos.filter((v) => plain(v.title).includes(plain(q.trim()))) ?? [], [d, q]);
  const free = shown.filter((v) => !v.live && !v.project);
  const all = free.length > 0 && free.every((v) => on.has(v.url));
  const flip = (urls: string[], yes: boolean) => setOn((s) => { const n = new Set(s); for (const u of urls) yes ? n.add(u) : n.delete(u); return n; });
  const picked = d?.videos.filter((v) => on.has(v.url)) ?? [];
  const long = picked.reduce((a, v) => a + v.duration, 0);
  const go = async () => {
    setBusy(true);
    try {
      if (follow && d && !d.follow) { await post("/api/follows", { url: d.url, recipe, ...rules }); setD({ ...d, follow: "new" }); }
      for (let i = 0; i < picked.length; i += 50) {
        const part = picked.slice(i, i + 50);
        await post<Summary[]>("/api/projects", { urls: part.map((v) => v.url), titles: Object.fromEntries(part.map((v) => [v.url, v.title])), recipe });
      }
      toast([picked.length && (picked.length === 1 ? "1 video queued" : `${picked.length} videos queued`), follow && `Following ${d!.title}`].filter(Boolean).join(". "));
      onClose();
    } catch (e) { toast((e as Error).message, true); }
    setBusy(false);
  };
  return (
    <Dialog title={d?.title ?? "Channel or playlist"} onClose={onClose} foot={d && <>
      <span className="dim">{picked.length ? `${picked.length} selected${long ? `, ${clock(long)} in total` : ""}` : follow ? "Only new videos will be cut." : "Choose the videos to cut."}</span>
      <button type="button" className="btn primary" disabled={busy || (!picked.length && !(follow && !d.follow))} onClick={go}>{busy ? "Starting" : picked.length ? (picked.length === 1 ? "Cut 1 video" : `Cut ${picked.length} videos`) : follow && !d.follow ? "Follow" : "Cut videos"}</button></>}>
      {fail ? <div className="solo-in"><p>{fail}</p><button type="button" className="btn" onClick={load}><Icon n="redo" />Try again</button></div>
        : !d ? <p className="dim">Reading the list of videos</p>
        : <div className="picker">
          {d.shelves.length > 0 && <Pick label="Show" value={shelf || d.url} onChange={turn} options={d.shelves.map((x) => ({ v: x.url, t: x.name }))} />}
          <div className="follow-box">
            {d.follow ? <p className="dim">You follow this one: new videos are cut on their own. <a href="#/settings/channels">Change</a></p> : <>
              <Toggle label="Follow: cut new videos automatically" hint="Clipper looks for new ones while it is running and cuts them with the recipe you have now." value={follow} onChange={setFollow} />
              {follow && <RulesForm v={rules} set={(x) => setRules({ ...rules, ...x })} />}</>}
          </div>
          <div className="pick-bar">
            <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && e.preventDefault()} placeholder="Search in titles" aria-label="Search in titles" />
            <button type="button" className="btn" disabled={!free.length} onClick={() => flip(free.map((v) => v.url), !all)}>{all ? "Select none" : `Select ${q ? "these" : "all"} ${free.length}`}</button>
          </div>
          <ul className="listed" aria-busy={!!shelf}>{shown.map((v) => (
            <li key={v.id}><label className={v.live || v.project ? "off" : ""}>
              <input type="checkbox" checked={on.has(v.url)} disabled={v.live || !!v.project} onChange={(e) => flip([v.url], e.target.checked)} />
              <span className="poster">{v.picture && <img src={v.picture} alt="" loading="lazy" referrerPolicy="no-referrer" onError={(e) => e.currentTarget.remove()} />}{v.duration > 0 && <time>{clock(v.duration)}</time>}</span>
              <span className="t">{v.title}{v.views > 0 && v.url.includes("twitch.tv") && <small>{`${v.views.toLocaleString("en")} ${v.views === 1 ? "view" : "views"}`}</small>}{v.live && <small>Live or not started yet</small>}{v.project && <small>Already added</small>}</span>
            </label></li>))}</ul>
          {!shown.length && <p className="dim">{shelf ? "Reading the list of videos" : q ? `No title matches “${q}”.` : "Nothing here at the moment."}</p>}
        </div>}
    </Dialog>
  );
}

const ago = (t: number) => {
  const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
};

/** Settings: the channels that are followed. */
export function ChannelsPart() {
  const { toast } = useStore();
  const [fs, setFs] = useState<Follow[] | null>(null);
  const [link, setLink] = useState(""), [open, setOpen] = useState(""), [busy, setBusy] = useState("");
  const [picker, setPicker] = useState("");
  const { boot } = useStore();
  const load = () => { get<Follow[]>("/api/follows").then(setFs).catch((e) => toast(e.message, true)); };
  useEffect(load, []);
  const put = (f: Follow) => setFs((x) => x?.map((y) => (y.id === f.id ? f : y)) ?? null);
  const change = async (f: Follow, v: Partial<Follow>) => {
    put({ ...f, ...v });
    try { put(await patch<Follow>(`/api/follows/${f.id}`, v)); } catch (e) { put(f); toast((e as Error).message, true); }
  };
  const check = async (f: Follow) => {
    setBusy(f.id);
    try {
      const r = await post<{ new: number; follow: Follow }>(`/api/follows/${f.id}/check`);
      put(r.follow);
      toast(r.new ? (r.new === 1 ? "1 new video queued" : `${r.new} new videos queued`) : "Nothing new");
    } catch (e) { toast((e as Error).message, true); load(); }
    setBusy("");
  };
  const look = async () => {
    try {
      const r = await post<{ lists: string[] }>("/api/links", { urls: [link] });
      if (!r.lists.length) return toast("That is not a link to a channel or a playlist.", true);
      setPicker(r.lists[0]); setLink("");
    } catch (e) { toast((e as Error).message, true); }
  };
  const recipeOf = (f: Follow) => boot.presets.find((p) => JSON.stringify(p.recipe) === JSON.stringify(f.recipe))?.id ?? "";
  if (!fs) return <p className="dim">Loading</p>;
  return (
    <>
      <p className="dim">New videos on these channels are downloaded and cut on their own, while Clipper is running.</p>
      <div className="inline"><input value={link} aria-label="Channel or playlist link" placeholder="Channel or playlist link" spellCheck={false} onChange={(e) => setLink(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (link.trim()) look(); } }} />
        <button type="button" className="btn" disabled={!link.trim()} onClick={look}><Icon n="plus" />Add</button></div>
      {picker && <Picker url={picker} recipe={lastRecipe(boot.defaults)} onClose={() => { setPicker(""); load(); }} />}
      {fs.length > 0 && <ul className="chans">{fs.map((f) => (
        <li key={f.id} className={f.paused ? "off" : ""}>
          <div className="head">
            <span className="t"><b>{f.title}</b><small className={f.error ? "bad" : ""}>{f.paused ? "Paused" : f.error || `Checked ${ago(f.checked)}, ${f.made === 1 ? "1 video" : `${f.made} videos`} cut so far`}</small></span>
            <button type="button" className="btn" disabled={busy === f.id} onClick={() => check(f)}><Icon n="redo" />{busy === f.id ? "Checking" : "Check now"}</button>
            <button type="button" className="btn quiet" aria-expanded={open === f.id} onClick={() => setOpen(open === f.id ? "" : f.id)}><Icon n="gear" />Change</button>
          </div>
          {open === f.id && <div className="chan-more">
            <Later v={f} save={(v) => change(f, v)} />
            <Pick label="Recipe" value={recipeOf(f)} onChange={(id) => { const p = boot.presets.find((x) => x.id === id); if (p) change(f, { recipe: p.recipe }); }}
              options={[...(recipeOf(f) ? [] : [{ v: "", t: "Set when you followed it" }]), ...boot.presets.map((p) => ({ v: p.id, t: p.name }))]} hint="Used for the videos cut from now on." />
            <div className="actions"><button type="button" className="btn" onClick={() => change(f, { paused: !f.paused })}><Icon n={f.paused ? "play" : "pause"} />{f.paused ? "Continue" : "Pause"}</button>
              <a className="btn quiet" href={f.url} target="_blank" rel="noreferrer">Open the channel</a>
              <Danger confirm="Stop following?" onConfirm={async () => { try { setFs(await del<Follow[]>(`/api/follows/${f.id}`)); } catch (e) { toast((e as Error).message, true); } }}><Icon n="trash" />Unfollow</Danger></div>
          </div>}
        </li>))}</ul>}
    </>
  );
}

/** Typing the words does not send a change for every letter. */
function Later({ v, save }: { v: Follow; save: (x: Partial<Rules>) => void }) {
  const [words, setWords] = useState(v.words);
  useEffect(() => {
    if (words === v.words) return;
    const t = setTimeout(() => save({ words }), 600);
    return () => clearTimeout(t);
  }, [words]);
  return <RulesForm v={{ ...v, words }} set={(x) => (x.words !== undefined ? setWords(x.words) : save(x))} />;
}
