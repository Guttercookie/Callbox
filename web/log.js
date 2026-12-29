// Call Log (v0.8.0): the on-stream feed of what's happening (joins, seats, swaps, venue changes,
// bans, picture changes). Newest at the bottom; each line fades after a few seconds.
// ?keep=<seconds> (default 8), ?max=<lines> (default 5), ?only=join,leave (filter kinds), ?mock
(() => {
  const q = new URLSearchParams(location.search);
  const KEEP = (Number(q.get("keep")) || 8) * 1000;
  const MAX = Number(q.get("max")) || 5;
  const ONLY = q.get("only") ? new Set(q.get("only").split(",")) : null;
  const box = document.getElementById("log");
  let last = 0;
  const OPENED = Date.now() / 1000 - 2;   // don't replay what happened before the page opened

  function add(e) {
    if (ONLY && !ONLY.has(e.kind)) return;
    const d = document.createElement("div");
    d.className = "line " + (e.kind || "");
    if (e.pic) { const im = document.createElement("img"); im.src = e.pic; d.appendChild(im); }
    const t = document.createElement("span"); t.textContent = e.text; d.appendChild(t);
    box.appendChild(d);
    requestAnimationFrame(() => d.classList.add("in"));
    while (box.children.length > MAX) box.firstChild.remove();
    setTimeout(() => d.classList.add("out"), KEEP);
    setTimeout(() => d.remove(), KEEP + 600);
  }

  function onState(s) {
    if (!s.events) return;
    for (const e of s.events) {
      // by time, not number, so it keeps working after Call Strip restarts (numbers start over)
      const k = e.t || e.n;
      if (k > last) { last = k; if (!e.t || e.t >= OPENED) add(e); }
    }
  }

  if (q.get("mock") !== null) {
    last = 0;
    const texts = [["join", "Sam joined"], ["seat", "Sam sat in seat 4"], ["swap", "Alex and Sam swapped seats"],
                   ["venue", "Now at the Theater"], ["ban", "Host banned Troll"], ["leave", "Alex left"]];
    let n = 0;
    setInterval(() => { const [k, t] = texts[n % texts.length]; n++; onState({ events: [{ n, kind: k, text: t }] }); }, 1500);
    return;
  }
  const es = new EventSource("/events");
  es.addEventListener("state", (ev) => { try { onState(JSON.parse(ev.data)); } catch (err) { console.error(err); } });
})();
