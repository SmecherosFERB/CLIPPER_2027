/** status 0 = the server did not answer at all */
export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}
/** Worth retrying on its own: the server is restarting or the network blinked. */
export const passing = (e: unknown) => e instanceof ApiError && (e.status === 0 || (e.status >= 502 && e.status <= 504));
const DOWN: Record<number, string> = { 401: "You need to sign in again. Reload the page.", 413: "The file is too large for the proxy in front of the server. Raise its limit or open the app directly.", 502: "The app is restarting. Try again in a few seconds.", 503: "The app is restarting. Try again in a few seconds.", 504: "The app is responding too slowly. Try again." };
const problem = (status: number, body: string) => {
  try {
    const d = JSON.parse(body).detail;
    const m = typeof d === "string" ? d : d?.[0]?.msg;
    if (m) return new ApiError(m, status);
  } catch { /* response without JSON */ }
  return new ApiError(DOWN[status] ?? `The server answered with error ${status}.`, status);
};
const pause = (ms: number) => new Promise((ok) => setTimeout(ok, ms));

async function once<T>(method: string, url: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  let r: Response;
  try {
    r = await fetch(url, {
      method,
      headers: body && !form ? { "Content-Type": "application/json" } : undefined,
      body: form ? body : body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The app is not responding. Check that Clipper is still running.", 0);
  }
  const text = await r.text().catch(() => "");
  if (!r.ok) throw problem(r.status, text);
  try { return JSON.parse(text); } catch { throw new ApiError("The response was lost on the way. Try again.", 0); }
}

/** Reads retry on their own across a short restart; commands do not, so nothing runs twice. */
async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  for (const wait of method === "GET" ? [400, 1200, 2500] : []) {
    try { return await once<T>(method, url, body); } catch (e) { if (!passing(e)) throw e; }
    await pause(wait);
  }
  return once<T>(method, url, body);
}
export const get = <T,>(u: string) => call<T>("GET", u);
export const post = <T,>(u: string, b: unknown = {}) => call<T>("POST", u, b);
export const put = <T,>(u: string, b?: unknown) => call<T>("PUT", u, b);
export const patch = <T,>(u: string, b: unknown) => call<T>("PATCH", u, b);
export const del = <T,>(u: string) => call<T>("DELETE", u);

/** Upload with progress (fetch does not report it for sending). */
export function upload<T>(url: string, form: FormData, onProgress: (x: number) => void): Promise<T> {
  return new Promise((ok, fail) => {
    const x = new XMLHttpRequest();
    x.open("POST", url);
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      try {
        if (x.status < 300) ok(JSON.parse(x.responseText));
        else fail(problem(x.status, x.responseText));
      } catch { fail(problem(x.status, "")); }
    };
    x.onerror = () => fail(new ApiError("The upload was interrupted. Check the connection to the server, then press again.", 0));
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
/** Accepts "90", "1:30" or "1:02:03". */
export const parseClock = (v: string): number | null => {
  const p = v.trim().split(":").map(Number);
  return !v.trim() || p.some((x) => !isFinite(x) || x < 0) || p.length > 3 ? null : p.reduce((a, x) => a * 60 + x, 0);
};
