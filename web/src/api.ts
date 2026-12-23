async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  let r: Response;
  try {
    r = await fetch(url, {
      method,
      headers: body && !form ? { "Content-Type": "application/json" } : undefined,
      body: form ? body : body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("Aplicația nu răspunde. Verifică dacă Clipper mai rulează.");
  }
  if (!r.ok) {
    let msg = `Eroare ${r.status}`;
    try {
      const d = (await r.json()).detail;
      msg = typeof d === "string" ? d : (d?.[0]?.msg ?? msg);
    } catch { /* răspuns fără JSON */ }
    throw new Error(msg);
  }
  return r.json();
}
export const get = <T,>(u: string) => call<T>("GET", u);
export const post = <T,>(u: string, b: unknown = {}) => call<T>("POST", u, b);
export const put = <T,>(u: string, b?: unknown) => call<T>("PUT", u, b);
export const patch = <T,>(u: string, b: unknown) => call<T>("PATCH", u, b);
export const del = <T,>(u: string) => call<T>("DELETE", u);

/** Încărcare cu progres (fetch nu îl oferă pentru trimitere). */
export function upload<T>(url: string, form: FormData, onProgress: (x: number) => void): Promise<T> {
  return new Promise((ok, fail) => {
    const x = new XMLHttpRequest();
    x.open("POST", url);
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      try {
        const d = JSON.parse(x.responseText);
        if (x.status < 300) ok(d);
        else fail(new Error(typeof d.detail === "string" ? d.detail : `Eroare ${x.status}`));
      } catch { fail(new Error(`Eroare ${x.status}`)); }
    };
    x.onerror = () => fail(new Error("Încărcarea s-a întrerupt."));
    x.send(form);
  });
}

export const clock = (t: number, tenths = false) => {
  const s = Math.max(0, tenths ? Math.floor(t * 10) / 10 : Math.floor(t));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const sec = tenths ? r.toFixed(1).padStart(4, "0") : String(r).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
};
export const megabytes = (b: number) => `${(b / 1048576).toFixed(b < 1e7 ? 1 : 0)} MB`;
/** Acceptă „90”, „1:30” sau „1:02:03”. */
export const parseClock = (v: string): number | null => {
  const p = v.trim().split(":").map(Number);
  return !v.trim() || p.some((x) => !isFinite(x) || x < 0) || p.length > 3 ? null : p.reduce((a, x) => a * 60 + x, 0);
};
