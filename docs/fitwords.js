// Fit words (Dec 15 2026): a number, score, date, time or hyphenated word never splits across two lines
// ("8-47-2", "11:01pm", "closing-line", "12/06"). Wraps those tokens in a no-wrap span as screens redraw.
(function () {
  const NW = "nw", SKIP = "SCRIPT,STYLE,TEXTAREA,INPUT,SVG,CANVAS,CODE,PRE";
  const tok = /\S+/g;
  function wrapNode(n) {
    const t = n.nodeValue; if (!t || t.length < 3) return;
    let m, last = 0, out = null; tok.lastIndex = 0;
    while ((m = tok.exec(t))) {
      const w = m[0];
      // tokens with a digit or an inner hyphen/slash/colon, short enough to fit on a line
      if (w.length > 2 && w.length <= 22 && /\d|\w[-–−\/:]\w/.test(w)) {
        out = out || document.createDocumentFragment();
        if (m.index > last) out.appendChild(document.createTextNode(t.slice(last, m.index)));
        const s = document.createElement("nw-t"); s.className = NW; s.textContent = w; out.appendChild(s);
        last = m.index + w.length;
      }
    }
    if (!out) return;
    if (last < t.length) out.appendChild(document.createTextNode(t.slice(last)));
    n.parentNode.replaceChild(out, n);
  }
  function walk(root) {
    if (!root || root.nodeType !== 1 || root.closest("." + NW) || SKIP.includes(root.tagName)) return;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n => {
      const p = n.parentElement; return p && !p.closest("." + NW + "," + SKIP.toLowerCase().split(",").join(",") + ",svg,canvas,[contenteditable]") ? 1 : 2; } });
    const list = []; let n; while ((n = w.nextNode())) list.push(n);
    list.forEach(wrapNode);
  }
  // a table with more columns than a phone is wide scrolls sideways inside its own box (words stay whole, nothing is cut off)
  function fitTables(root) {
    (root.matches && root.matches("table") ? [root] : [...root.querySelectorAll("table")]).forEach(t => {
      if (!t.offsetParent || t.parentElement.classList.contains("tscroll")) return;
      const box = t.parentElement; if (t.getBoundingClientRect().width <= box.clientWidth + 1) return;
      const w = document.createElement("div"); w.className = "tscroll"; t.parentNode.insertBefore(w, t); w.appendChild(t);
    });
  }
  let q = new Set(), tmr = 0;
  function flush() { tmr = 0; const roots = [...q]; q = new Set(); roots.forEach(r => { if (r.isConnected) { walk(r); fitTables(r); } }); }
  function queue(r) { q.add(r); if (!tmr) tmr = setTimeout(flush, 60); }
  const mo = new MutationObserver(ms => { for (const m of ms) { m.addedNodes.forEach(a => { if (a.nodeType === 1 && !a.classList.contains(NW)) queue(a); else if (a.nodeType === 3 && a.parentElement && !a.parentElement.closest("." + NW)) queue(a.parentElement); }); } });
  function start() { mo.observe(document.body, { childList: true, subtree: true }); queue(document.body); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
