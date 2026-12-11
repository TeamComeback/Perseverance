// Phone load test (Dec 10 2026). Serves docs/ locally, opens the dashboard at phone width with the CPU slowed 4x
// (a mid-range phone), and times how long Tonight takes to appear, cold and warm. Writes docs/data/ui_perf.json; the
// Designer reads it and flags a slide. Usage: node tools/ui_perf.js
const http = require("http"), fs = require("fs"), path = require("path");
let chromium;
try { ({chromium} = require("playwright")); } catch (e) { ({chromium} = require(process.env.PW || "/home/claude/.npm-global/lib/node_modules/playwright")); }
const DOCS = path.join(__dirname, "..", "docs"), OUT = path.join(DOCS, "data", "ui_perf.json");
const TYPES = {".json": "application/json", ".html": "text/html", ".js": "text/javascript", ".css": "text/css"};
const srv = http.createServer((q, r) => {
  const f = path.join(DOCS, decodeURIComponent(q.url.split("?")[0]).replace(/\/$/, "/index.html"));
  fs.readFile(f, (e, d) => { if (e) { r.writeHead(404); r.end(); return; }
    r.writeHead(200, {"content-type": TYPES[path.extname(f)] || "application/octet-stream", "cache-control": "max-age=600"}); r.end(d); });
}).listen(0);
(async () => {
  const port = srv.address().port, b = await chromium.launch();
  const ctx = await b.newContext({viewport: {width: 390, height: 844}}), p = await ctx.newPage(), c = await ctx.newCDPSession(p);
  await c.send("Emulation.setCPUThrottlingRate", {rate: 4});
  let bytes = 0, reqs = 0; const errs = [];
  p.on("requestfinished", async rq => { reqs++; const s = await rq.sizes().catch(() => null); if (s) bytes += s.responseBodySize; });
  p.on("pageerror", e => errs.push(e.message));
  const run = async () => { const t0 = Date.now(); await p.goto(`http://localhost:${port}/index.html`);
    await p.waitForFunction(() => { const v = document.querySelector("#v-today"); return v && v.innerText.length > 200; }, {timeout: 60000});
    return Date.now() - t0; };
  const cold = await run(), coldBytes = bytes, coldReqs = reqs; bytes = 0; reqs = 0;
  const warm = await run();
  await b.close(); srv.close();
  let doc = {}; try { doc = JSON.parse(fs.readFileSync(OUT, "utf8")); } catch (e) {}
  const row = {at: new Date().toISOString(), cold_ms: cold, warm_ms: warm, kb: Math.round(coldBytes / 1000), requests: coldReqs, errors: errs.slice(0, 3)};
  const hist = (doc.history || []).concat([row]).slice(-60);
  const base = hist.slice(0, -1).slice(-7).map(x => x.cold_ms).sort((a, b) => a - b);
  const med = base.length ? base[Math.floor(base.length / 2)] : null;
  const flag = cold > 3500 ? "slow: Tonight took over 3.5s on a mid-range phone" : med && cold > med * 1.3 ? `slower than the last week (${med} ms)` : null;
  fs.writeFileSync(OUT, JSON.stringify({updated: row.at, latest: row, flag, budget_ms: 3500, history: hist}));
  console.log(`[ui_perf] Tonight in ${cold} ms cold, ${warm} ms warm, ${row.kb} KB over ${coldReqs} requests${flag ? " · " + flag : ""}`);
})().catch(e => { console.log("[ui_perf] failed: " + e.message); process.exit(0); });
