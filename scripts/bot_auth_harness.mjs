/* DRIVE THE CRAWLER'S TWO PUBLIC ADDRESSES AS THE EDGE WOULD (Web Bot Auth,
 * 2026-12-19): /.well-known/http-message-signatures-directory and /crawler,
 * each through the real root middleware (gate, CSP, owner cookie, cache
 * rules) with its own route as next(), signed out. Plus one board path,
 * signed out, so a gate that is not running cannot pass for one that lets
 * these two through. Prints one JSON object; selftest.py
 * (check_the_key_directory_and_crawler_page_are_served_open) asserts on it.
 * HTMLRewriter is never reached: neither path is "/". */
const { onRequest } = await import(new URL("../functions/_middleware.js", import.meta.url));
const dir = await import(new URL("../functions/.well-known/http-message-signatures-directory.js", import.meta.url));
const crawler = await import(new URL("../functions/crawler.js", import.meta.url));
const { DIRECTORY } = await import(new URL("../functions/_bot_directory.js", import.meta.url));
const { OPEN, GATED } = await import(new URL("../functions/_gate.js", import.meta.url));

globalThis.fetch = async () => { throw new Error("no network in the harness"); };

async function drive(path, route, method = "GET") {
  const request = new Request("https://sledjobs.com" + path, { method });
  const ctx = {
    request, env: {}, params: {}, data: {}, waitUntil() {},
    next: async () => route ? route({ request, env: {} })
      : new Response("board", { status: 200, headers: { "content-type": "text/plain" } }),
  };
  const res = await onRequest(ctx);
  const headers = {};
  for (const [k, v] of res.headers) headers[k] = v;
  return { status: res.status, headers, body: method === "HEAD" ? "" : await res.text() };
}

const out = {
  gated: GATED,
  open: [...OPEN].sort(),
  directory_file: DIRECTORY,
  directory: await drive("/.well-known/http-message-signatures-directory", dir.onRequestGet),
  directory_head: await drive("/.well-known/http-message-signatures-directory", dir.onRequestHead, "HEAD"),
  directory_away: await (async () => {
    const r = await dir.onRequestGet({ request: new Request("https://x.pages.dev/.well-known/http-message-signatures-directory") });
    return { status: r.status, location: r.headers.get("location") };
  })(),
  crawler: await drive("/crawler", crawler.onRequestGet),
  crawler_light: (() => crawler.page("light"))().includes('data-theme="light"'),
  crawler_ua: crawler.UA,
  board_signed_out: await drive("/data/board.json", null),
};
console.log(JSON.stringify(out));
