// Loaded BEFORE the official CLI. No credentials, endpoints or bundles are modified.
// The CLI's WebClient captures global fetch in its constructor.
const originalFetch = globalThis.fetch;
if (typeof originalFetch !== "function") {
  throw new Error("Studio paid-call guard requires Node with built-in fetch");
}
const paidPath = "/aigc/api/generate/model3d/submit";
let attempted = false;
const guidance = "Studio paid-call guard: submission uncertain or rejected; do not resubmit. Inspect task history and balance.";

async function guardedFetch(input, init) {
  const url = new URL(input instanceof Request ? input.url : input);
  let pathname;
  try {
    pathname = decodeURIComponent(url.pathname);
  } catch {
    throw new Error("Studio paid-call guard: invalid URL path encoding; blocked before network");
  }
  // Do not let a proxy's additional decoding conceal the paid endpoint.
  if (/%[0-9a-f]{2}/i.test(pathname)) {
    throw new Error("Studio paid-call guard: nested URL path encoding; blocked before network");
  }
  // The CLI concatenates webBase + paidPath. webBase may contain a proxy prefix.
  if (!pathname.replace(/\/+$/, "").endsWith(paidPath)) {
    return originalFetch(input, init);
  }
  const method = String(init?.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
  if (method !== "POST" || attempted) {
    throw new Error("Studio paid-call guard: repeated or unsupported paid submission blocked before network");
  }
  // Claim BEFORE sending, including network failures and ambiguous responses.
  attempted = true;
  const response = await originalFetch(input, { ...init, redirect: "manual" });
  if (!response.ok) throw new Error(guidance);
  let body;
  try {
    body = await response.clone().json();
  } catch {
    throw new Error(guidance);
  }
  // In particular, never let code=401 reach the CLI's auth-refresh/replay branch.
  if (body?.code !== 200) throw new Error(guidance);
  return response;
}

Object.defineProperty(globalThis, "fetch", {
  value: guardedFetch, writable: false, configurable: false,
});
