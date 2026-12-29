// Venue Designer (v0.6.0). Opens from Call Strip (Venues tab -> Edit seats...) in its own window,
// or as an OBS custom browser dock. Shows the venue like OBS does (backdrop, row layers, puppets on
// sticks) with handles on top: rows you drag, seats, layer lines. Every change saves on its own.
(() => {
  const KEY = window.CALLSTRIP_KEY;
  const ROW_TOL = 0.035;
  const $ = (id) => document.getElementById(id);
  const box = $("box"), stage = $("stage");
  const NS = "http://www.w3.org/2000/svg";

  let data = null;          // last /api/designer answer
  let doc = null;           // what's being edited: rows, seats (free), fill, seating, spill
  const ZL = 100000;        // same stacking as the venue page
  let assign = {};          // picked seats: person -> seat id
  let sel = new Set();      // "row:<id>" | "seat:<id>" (free) | "rseat:<id>" (one seat of a row)
  const undoStack = [], redoStack = [];
  let W = 960, H = 540;
  let drag = null, saveTimer = null, lastEdit = 0;
  let previewMode = "call";

  // ---- talking to Call Strip -----------------------------------------------------------------
  async function api(method, path, body) {
    const r = await fetch("/api" + path, {
      method, headers: { "X-CallStrip-Key": KEY, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
    return r.json();
  }
  async function load(name) {
    data = await api("GET", "/designer" + (name ? "?venue=" + encodeURIComponent(name) : ""));
    const v = data.venue;
    doc = v ? {
      rows: v.rows, seats: v.seats,
      fill: v.fill, seating: v.seating, spill: v.spill, joystick: v.joystick !== false, prompt: v.prompt || "",
    } : null;
    assign = v ? { ...v.assign } : {};
    sel.clear(); undoStack.length = 0; redoStack.length = 0;
    fillVenues(); syncToolbar(); render(true);
  }
  async function refreshPeople() {
    if (!data || !data.venue || drag || Date.now() - lastEdit < 1500) return;
    if (document.activeElement && document.activeElement.tagName === "INPUT") return;   // don't steal focus mid-typing
    try {
      const d = await api("GET", "/designer?venue=" + encodeURIComponent(data.venue.name));
      data.people = d.people; data.order = d.order;
      if (d.venue) { assign = { ...d.venue.assign }; data.venue.assign = d.venue.assign; }
      render(false);
    } catch (e) { /* app closed or restarting */ }
  }
  function save() {
    lastEdit = Date.now();
    for (const x of doc.seats) delete x._raw;
    $("saved").textContent = "Saving…";
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      try {
        await api("POST", "/venue", { venue: data.venue.name, ...doc });
        $("saved").textContent = "Saved";
      } catch (e) { $("saved").textContent = "Couldn't save: " + e.message; }
    }, 250);
  }
  async function seatPerson(pid, seatId) {
    lastEdit = Date.now();
    if (seatId) { for (const p in assign) if (assign[p] === seatId) delete assign[p]; assign[pid] = seatId; }
    else delete assign[pid];
    render(false);
    try { const r = await api("POST", "/assign", { venue: data.venue.name, pid, seat_id: seatId }); assign = r.assign; }
    catch (e) { $("saved").textContent = "Couldn't seat them: " + e.message; }
    render(false);
  }

  // ---- history ---------------------------------------------------------------------------------
  const snap = () => JSON.stringify(doc);
  function remember() { undoStack.push(snap()); if (undoStack.length > 200) undoStack.shift(); redoStack.length = 0; }
  function undo() { if (!undoStack.length) return; redoStack.push(snap()); doc = JSON.parse(undoStack.pop()); cleanSel(); syncToolbar(); render(false); save(); }
  function redo() { if (!redoStack.length) return; undoStack.push(snap()); doc = JSON.parse(redoStack.pop()); cleanSel(); syncToolbar(); render(false); save(); }

  // ---- seats (same rules as core/venues.py) -------------------------------------------------------
  const newId = (p) => p + Math.random().toString(16).slice(2, 8);
  function rowSeats(r) {
    const out = [], skip = new Set(r.skip || []);
    for (let k = 0; k < r.n; k++) {
      if (skip.has(k)) continue;
      const x = r.n === 1 ? (r.x0 + r.x1) / 2 : r.x0 + ((r.x1 - r.x0) * k) / (r.n - 1);
      out.push({ id: `${r.id}.${k}`, x, y: r.y, s: r.s, row: r.id, k, behind: r.behind ?? null });
    }
    return out;
  }
  function allSeats() {
    const seats = [...doc.rows.flatMap(rowSeats), ...doc.seats.map((x) => ({ ...x, row: null }))];
    seats.sort((a, b) => a.y - b.y);
    const groups = [];
    for (const x of seats) {
      const g = groups[groups.length - 1];
      if (g && Math.abs(g[g.length - 1].y - x.y) <= ROW_TOL) g.push(x); else groups.push([x]);
    }
    if (doc.fill !== "back") groups.reverse();
    const out = groups.flatMap((g) => g.sort((a, b) => a.x - b.x));
    out.forEach((x, i) => { x.num = i + 1; });
    return out;
  }
  const seatPx = (s) => (data.venue.size || 240) * s * (H / 1080);

  // who sits where, for the preview
  function placements(seats) {
    if (previewMode === "off") return [];
    const people = data.people || [];
    if (previewMode === "test" || !people.some((p) => p.here)) {
      return seats.map((x) => ({ seat: x, p: { id: "t" + x.num, name: "Test " + x.num, test: true } }));
    }
    const byId = Object.fromEntries(people.map((p) => [p.id, p]));
    if (doc.seating === "picked") {
      const bySeat = Object.fromEntries(seats.map((x) => [x.id, x]));
      return Object.entries(assign).filter(([pid, sid]) => bySeat[sid] && byId[pid])
        .map(([pid, sid]) => ({ seat: bySeat[sid], p: byId[pid] }));
    }
    const order = (data.order || []).filter((id) => byId[id] && byId[id].here);
    return order.slice(0, seats.length).map((id, i) => ({ seat: seats[i], p: byId[id] }));
  }
  const testPics = {};
  function testPic(n) {
    if (testPics[n]) return testPics[n];
    const c = document.createElement("canvas"); c.width = c.height = 128;
    const g = c.getContext("2d");
    g.fillStyle = "#fff"; g.beginPath(); g.arc(64, 64, 63, 0, 7); g.fill();
    g.fillStyle = `hsl(${(n * 67) % 360} 55% 50%)`; g.beginPath(); g.arc(64, 64, 58, 0, 7); g.fill();
    g.fillStyle = "#fff"; g.font = "bold 54px Segoe UI, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText(String(n), 64, 67);
    return (testPics[n] = c.toDataURL());
  }

  // ---- drawing -------------------------------------------------------------------------------------
  function fit() {
    const [cw, ch] = data && data.canvas ? data.canvas : [1920, 1080];
    const bw = box.clientWidth - 20, bh = box.clientHeight - 20;
    const k = Math.min(bw / cw, bh / ch);
    W = Math.max(200, Math.floor(cw * k)); H = Math.max(112, Math.floor(ch * k));
    stage.style.width = W + "px"; stage.style.height = H + "px";
  }
  function el(tag, attrs, parent) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function render(full) {
    if (!data || !doc) { stage.innerHTML = '<div style="padding:20px;color:#9a94a8">Add a venue in Call Strip\'s Venues tab first.</div>'; return; }
    fit();
    const v = data.venue;
    stage.textContent = "";
    if (v.bg) { const b = document.createElement(v.bg_kind === "video" ? "video" : "img"); b.className = "bg"; b.src = v.bg; if (v.bg_kind === "video") { b.muted = true; b.loop = true; b.autoplay = true; } stage.appendChild(b); }
    else { const g = document.createElement("div"); g.className = "grid"; stage.appendChild(g); }
    v.layers.forEach((l, i) => {
      if (!l.url) return;
      const im = document.createElement("img"); im.className = "layer"; im.src = l.url;
      im.style.zIndex = String((i + 1) * ZL); stage.appendChild(im);
    });
    if (v.fg) { const f = document.createElement("img"); f.className = "fg"; f.src = v.fg; f.style.zIndex = "99990"; stage.appendChild(f); }

    const seats = allSeats();
    // puppets, standing still so they're easy to place
    const stickLen = Number(data.stick_len) || 0.75;
    for (const { seat, p } of placements(seats)) {
      const size = seatPx(seat.s);
      const d = document.createElement("div");
      d.className = "pup" + (p.here === false ? " away" : "");
      d.style.left = seat.x * W - size / 2 + "px"; d.style.top = seat.y * H - size + "px";
      d.style.width = size + "px"; d.style.height = size * (1 + stickLen) + "px";
      d.style.zIndex = String((seat.behind ?? v.layers.length) * ZL + Math.round(seat.y * H));
      const st = document.createElement("img"); st.className = "stick"; st.src = data.stick;
      const sh = stickLen * size + size * 0.45, sw = Math.max(2, sh * (40 / 888));
      Object.assign(st.style, { height: sh + "px", width: sw + "px", marginLeft: -sw / 2 + "px", top: size * 0.55 + "px" });
      const im = document.createElement("img"); im.className = "pic";
      im.src = p.test ? testPic(seat.num) : (p.pic || testPic(seat.num));
      Object.assign(im.style, { width: size + "px", height: size + "px" });
      d.append(st, im); stage.appendChild(d);
    }
    drawOverlay(seats);
    renderSide(seats);
    $("undo").disabled = !undoStack.length; $("redo").disabled = !redoStack.length; $("del").disabled = !sel.size;
  }

  function drawOverlay(seats) {
    const svg = el("svg", { class: "ov", viewBox: `0 0 ${W} ${H}` });
    stage.appendChild(svg);
    const owner = {};
    for (const pid in assign) owner[assign[pid]] = pid;
    const names = Object.fromEntries((data.people || []).map((p) => [p.id, p.name]));
    // row grab-lines go underneath the seats, so seats in front rows stay clickable
    for (const r of doc.rows) {
      const y = r.y * H;
      el("line", { class: "rowhit", x1: r.x0 * W, x2: r.x1 * W, y1: y, y2: y, "data-key": "row:" + r.id }, svg);
    }
    if (doc.spill) el("line", { class: "spill", x1: 0, x2: W, y1: (data.overflow_y || 0.97) * H, y2: (data.overflow_y || 0.97) * H }, svg);
    // seat cards
    for (const x of seats) {
      const size = seatPx(x.s);
      const key = x.row ? "rseat:" + x.id : "seat:" + x.id;
      const isSel = sel.has(key) || (x.row && sel.has("row:" + x.row));
      const taken = doc.seating === "picked" && owner[x.id];
      const r = el("rect", { x: x.x * W - size / 2, y: x.y * H - size, width: size, height: size, rx: size * 0.5,
        class: "card" + (x.row ? " inrow" : "") + (taken ? " taken" : "") + (isSel ? " sel" : ""),
        "data-key": key, "data-seat": x.id }, svg);
      r.dataset.row = x.row || "";
      // seat number in a small tag at the top of the seat, so it never hides who's sitting there
      const fs = Math.max(10, Math.min(15, size * 0.16));
      const tagW = fs * (String(x.num).length * 0.62 + 1.1);
      const behind = x.behind !== null && x.behind !== undefined;
      el("rect", { x: x.x * W - tagW / 2, y: x.y * H - size - fs * 0.7, width: tagW, height: fs * 1.4, rx: fs * 0.7,
        class: "numtag" + (isSel ? " on" : "") + (behind ? " behind" : "") }, svg);
      const t = el("text", { x: x.x * W, y: x.y * H - size + fs * 0.35, "text-anchor": "middle", class: "num", "font-size": fs }, svg);
      t.textContent = x.num;
      if (taken) {
        const w = el("text", { x: x.x * W, y: x.y * H + 12, "text-anchor": "middle", class: "who", "font-size": 11 }, svg);
        w.textContent = names[owner[x.id]] || "away";
      }
    }
    // rows: a line at seat height with round ends
    for (const r of doc.rows) {
      const y = r.y * H, x0 = r.x0 * W, x1 = r.x1 * W, isSel = sel.has("row:" + r.id);
      el("line", { class: "rowline" + (isSel ? " sel" : ""), x1: x0, x2: x1, y1: y, y2: y }, svg);
      for (const end of ["x0", "x1"]) {
        el("circle", { class: "grip" + (isSel ? " sel" : ""), cx: end === "x0" ? x0 : x1, cy: y, r: 7,
          "data-key": "row:" + r.id, "data-grip": end }, svg);
      }
    }
    if (drag && drag.mode === "box") {
      const [a, b] = [drag.start, drag.now];
      el("rect", { class: "box", x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), width: Math.abs(a.x - b.x), height: Math.abs(a.y - b.y) }, svg);
    }
    svg.addEventListener("pointerdown", onDown);
    svg.addEventListener("dblclick", onDouble);
    svg.addEventListener("wheel", onWheel, { passive: false });
  }

  // ---- side panel ------------------------------------------------------------------------------------
  function renderSide(seats) {
    const sp = $("selPanel"), pp = $("peoplePanel");
    sp.innerHTML = ""; pp.innerHTML = "";
    const keys = [...sel];
    const rows = keys.filter((k) => k.startsWith("row:")).map((k) => doc.rows.find((r) => r.id === k.slice(4))).filter(Boolean);
    const frees = keys.filter((k) => k.startsWith("seat:")).map((k) => doc.seats.find((x) => x.id === k.slice(5))).filter(Boolean);
    const rseats = keys.filter((k) => k.startsWith("rseat:")).map((k) => k.slice(6));
    const h = (txt) => { const e = document.createElement("h3"); e.textContent = txt; return e; };
    const muted = (txt) => { const e = document.createElement("div"); e.className = "muted"; e.textContent = txt; return e; };
    const ctl = (...kids) => { const e = document.createElement("div"); e.className = "ctl"; e.append(...kids); return e; };
    const btn = (txt, fn, cls) => { const b = document.createElement("button"); b.textContent = txt; b.onclick = fn; if (cls) b.className = cls; return b; };
    const label = (txt) => { const s = document.createElement("span"); s.textContent = txt; return s; };
    const slider = (val, lo, hi, step, fn) => {
      const r = document.createElement("input"); r.type = "range"; r.min = lo; r.max = hi; r.step = step; r.value = val;
      r.onpointerdown = () => remember(); r.oninput = () => { fn(Number(r.value)); render(false); }; r.onchange = () => save();
      return r;
    };
    const layers = data.venue.layers;
    // "Draw: in front of everything / behind <picture>" for rows and loose seats
    const drawPick = (items) => {
      const sl = document.createElement("select");
      const o0 = document.createElement("option"); o0.value = ""; o0.textContent = "In front of everything"; sl.appendChild(o0);
      layers.forEach((l, i) => { const o = document.createElement("option"); o.value = String(i); o.textContent = `Behind ${l.name}`; sl.appendChild(o); });
      const vals = new Set(items.map((t) => (t.behind ?? "") + ""));
      sl.value = vals.size === 1 ? [...vals][0] : "";
      sl.onchange = () => { remember(); const b = sl.value === "" ? null : Number(sl.value); items.forEach((t) => { t.behind = b; }); render(false); save(); };
      return ctl(label("Draw"), sl);
    };
    if (!sel.size) {
      sp.append(h(data.venue.name), muted(`${seats.length} seat${seats.length === 1 ? "" : "s"}. Click a row or seat to edit it, or use + Row.`));
      if (doc.seating === "picked") {
        const inp = document.createElement("input");
        inp.type = "text"; inp.className = "grow"; inp.placeholder = "Scan here to pick your seat in the remote";
        inp.value = doc.prompt || ""; inp.maxLength = 120;
        inp.onfocus = () => remember();
        inp.oninput = () => { doc.prompt = inp.value; save(); };
        sp.append(muted("When you switch to this venue, the remote's QR shows with this text (only while the remote is on):"), ctl(inp));
      }
      if (layers.length) sp.append(muted("Row layers: click a row and set Draw to \"Behind <picture>\" for rows that should be covered by it. Theater: the back row goes behind the front-row picture, so its puppets peek over the chairs and between them. Purple seat numbers are behind a picture."));
    } else if (rows.length === 1 && sel.size === 1) {
      const r = rows[0];
      const n = document.createElement("b"); n.textContent = r.n;
      const step = (d) => { remember(); r.n = Math.max(1, Math.min(40, r.n + d)); r.skip = (r.skip || []).filter((k) => k < r.n); render(false); save(); };
      sp.append(h("Row"), ctl(label("Seats"), btn("−", () => step(-1)), n, btn("+", () => step(1))),
        ctl(label("Size"), slider(r.s, 0.2, 3, 0.01, (v) => { r.s = v; })),
        ...(layers.length ? [drawPick([r])] : []),
        muted("Drag the line to move it, the round ends to make it wider or narrower. Scroll on it to add or remove seats."),
        ctl(btn("Delete row", () => delSelected(), "danger")));
      if ((r.skip || []).length) sp.append(ctl(btn(`Put ${r.skip.length} pulled-out seat${r.skip.length > 1 ? "s" : ""} back`, () => { remember(); doc.seats = doc.seats.filter((x) => !x.id.startsWith(r.id + ".")); r.skip = []; render(false); save(); })));
    } else if (frees.length === 1 && sel.size === 1) {
      const x = frees[0];
      sp.append(h("Seat"), ctl(label("Size"), slider(x.s, 0.2, 3, 0.01, (v) => { x.s = v; })));
      if (layers.length) sp.append(drawPick([x]));
      const m = /^(.+)\.(\d+)$/.exec(x.id);
      const row = m && doc.rows.find((r) => r.id === m[1]);
      if (row) sp.append(ctl(btn("Put back in its row", () => { remember(); row.skip = (row.skip || []).filter((k) => k !== Number(m[2])); doc.seats = doc.seats.filter((s) => s !== x); sel.clear(); render(false); save(); })));
      sp.append(ctl(btn("Delete seat", () => delSelected(), "danger")));
    } else if (rseats.length === 1 && sel.size === 1) {
      sp.append(h("Seat in a row"), muted("Drag it to pull it out of the row and place it yourself, or delete just this seat."),
        ctl(btn("Delete this seat", () => delSelected(), "danger")));
    } else {
      sp.append(h(`${sel.size} selected`), muted("Drag any of them to move them together. Arrow keys nudge (Shift = more)."));
      const things = [...rows, ...frees];
      if (layers.length && things.length) sp.append(drawPick(things));
      if (things.length > 1) {
        sp.append(ctl(btn("Same height", () => { remember(); const y = things[0].y; things.forEach((t) => { t.y = y; }); render(false); save(); }),
          btn("Space evenly", () => { remember(); const xs = things.map((t) => t.x ?? (t.x0 + t.x1) / 2); const lo = Math.min(...xs), hi = Math.max(...xs);
            things.sort((a, b) => (a.x ?? a.x0) - (b.x ?? b.x0)).forEach((t, i) => { const nx = lo + ((hi - lo) * i) / (things.length - 1); if (t.x !== undefined) t.x = nx; else { const w = t.x1 - t.x0; t.x0 = nx - w / 2; t.x1 = nx + w / 2; } });
            render(false); save(); })));
      }
      sp.append(ctl(btn("Delete selected", () => delSelected(), "danger")));
    }

    // people
    const people = (data.people || []).filter((p) => p.here || assign[p.id]);
    if (doc.seating === "picked") {
      pp.append(h("People"), muted("Drag someone onto a seat to seat them. Friends can pick their own seat from the remote (coming in part 3)."));
      const num = Object.fromEntries(seats.map((x) => [x.id, x.num]));
      for (const p of people) {
        const row = document.createElement("div");
        row.className = "person" + (p.here ? "" : " away");
        const pic = document.createElement(p.pic ? "img" : "div"); if (p.pic) pic.src = p.pic; else pic.className = "dot";
        const nm = document.createElement("div"); nm.className = "nm"; nm.textContent = p.name;
        const st = document.createElement("div"); st.className = "st";
        st.textContent = assign[p.id] && num[assign[p.id]] ? `seat ${num[assign[p.id]]}` : "no seat";
        if (!p.here) st.textContent += " · away";
        row.append(pic, nm);
        if (p.role) { const r = document.createElement("span"); r.className = "role " + p.role; r.textContent = p.role === "sm" ? "SM" : "friend"; row.append(r); }
        row.append(st);
        if (assign[p.id]) row.append(btn("Unseat", (e) => { e.stopPropagation(); seatPerson(p.id, null); }));
        row.addEventListener("pointerdown", (e) => { if (e.target.tagName !== "BUTTON") startPersonDrag(e, p); });
        pp.append(row);
      }
      if (!people.length) pp.append(muted("Nobody in the call yet."));
    } else {
      pp.append(h("Fill order"), muted("Lineup order: people fill seats 1, 2, 3… by priority, then by who joined first. Switch Seating to Picked seats to seat people yourself."));
    }
  }

  // ---- mouse ---------------------------------------------------------------------------------------------
  const pt = (e) => { const r = stage.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  function cleanSel() {
    const ok = (k) => (k.startsWith("row:") && doc.rows.some((r) => r.id === k.slice(4)))
      || (k.startsWith("seat:") && doc.seats.some((x) => x.id === k.slice(5)))
      || (k.startsWith("rseat:") && allSeats().some((x) => x.id === k.slice(6)));
    sel = new Set([...sel].filter(ok));
  }
  function onDown(e) {
    if (e.button !== 0) return;
    const t = e.target, key = t.dataset && t.dataset.key;
    const p = pt(e);
    const multi = e.ctrlKey || e.shiftKey || e.metaKey;
    if (!key) {
      if (!multi) sel.clear();
      drag = { mode: "box", start: p, now: p, base: new Set(sel) };
    } else {
      // a seat inside a selected row moves the row; a seat inside an unselected row selects the row
      let k = key;
      if (k.startsWith("rseat:") && !sel.has(k)) k = "row:" + t.dataset.row;
      if (multi) { if (sel.has(k)) sel.delete(k); else sel.add(k); }
      else if (!sel.has(k)) sel = new Set([k]);
      drag = { mode: t.dataset.grip ? "grip" : "move", grip: t.dataset.grip, key: k, start: p, last: p, moved: false };
    }
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
    render(false);
  }
  function onMove(e) {
    if (!drag) return;
    const p = pt(e);
    if (drag.mode === "box") {
      drag.now = p;
      const x0 = Math.min(drag.start.x, p.x) / W, x1 = Math.max(drag.start.x, p.x) / W;
      const y0 = Math.min(drag.start.y, p.y) / H, y1 = Math.max(drag.start.y, p.y) / H;
      sel = new Set(drag.base);
      for (const r of doc.rows) if (r.y >= y0 && r.y <= y1 && r.x1 >= x0 && r.x0 <= x1) sel.add("row:" + r.id);
      for (const x of doc.seats) if (x.x >= x0 && x.x <= x1 && x.y >= y0 && x.y <= y1) sel.add("seat:" + x.id);
      render(false);
      return;
    }
    const dx = (p.x - drag.last.x) / W, dy = (p.y - drag.last.y) / H;
    if (!drag.moved) {
      if (Math.hypot(p.x - drag.start.x, p.y - drag.start.y) < 3) return;
      drag.moved = true; remember();
      // dragging one seat out of a row: it becomes a free seat with the same id (picks stay)
      if (drag.key.startsWith("rseat:") && sel.size === 1) {
        const id = drag.key.slice(6), m = /^(.+)\.(\d+)$/.exec(id);
        const r = doc.rows.find((r) => r.id === m[1]);
        const x = rowSeats(r).find((x) => x.id === id);
        r.skip = [...new Set([...(r.skip || []), Number(m[2])])];
        doc.seats.push({ id, x: x.x, y: x.y, s: x.s, behind: r.behind ?? null });
        sel = new Set(["seat:" + id]);
      }
    }
    drag.last = p;
    if (drag.mode === "grip") {
      const r = doc.rows.find((r) => "row:" + r.id === drag.key);
      if (r) { r[drag.grip] = Math.min(1.1, Math.max(-0.1, r[drag.grip] + dx)); if (r.x0 > r.x1) { [r.x0, r.x1] = [r.x1, r.x0]; drag.grip = drag.grip === "x0" ? "x1" : "x0"; } }
    } else {
      moveSel(dx, dy, true);
    }
    render(false);
  }
  function moveSel(dx, dy, snap) {
    for (const k of sel) {
      if (k.startsWith("row:")) { const r = doc.rows.find((r) => r.id === k.slice(4)); if (r) { r.y = clampY(r.y + dy); r.x0 += dx; r.x1 += dx; } }
      else if (k.startsWith("seat:")) {
        const x = doc.seats.find((x) => x.id === k.slice(5));
        if (x) { x.x = Math.min(1.1, Math.max(-0.1, x.x + dx)); x._raw = clampY((x._raw ?? x.y) + dy); x.y = x._raw; }
      }
    }
    // one loose seat near a row's height snaps onto it
    if (snap && sel.size === 1) {
      const k = [...sel][0];
      if (k.startsWith("seat:")) {
        const x = doc.seats.find((x) => x.id === k.slice(5));
        const near = doc.rows.find((r) => Math.abs(r.y - x._raw) < 0.012);
        x.y = near ? near.y : x._raw;
      }
    }
  }
  const clampY = (y) => Math.min(1.25, Math.max(0.02, y));
  function onUp() {
    window.removeEventListener("pointermove", onMove);
    const d = drag; drag = null;
    for (const x of doc.seats) delete x._raw;
    if (d && d.moved) save();
    render(false);
  }
  function onDouble(e) {
    if (e.target.dataset && e.target.dataset.key) return;
    const p = pt(e);
    remember();
    const id = newId("s");
    doc.seats.push({ id, x: p.x / W, y: p.y / H, s: 1 });
    sel = new Set(["seat:" + id]);
    render(false); save();
  }
  function onWheel(e) {
    const key = e.target.dataset && e.target.dataset.key;
    let k = key && key.startsWith("rseat:") ? "row:" + e.target.dataset.row : key;
    if (!k && sel.size === 1) k = [...sel][0];
    if (!k) return;
    e.preventDefault();
    const up = e.deltaY < 0;
    remember();
    if (k.startsWith("row:")) {
      const r = doc.rows.find((r) => r.id === k.slice(4));
      if (e.shiftKey) r.s = Math.min(3, Math.max(0.2, r.s * (up ? 1.05 : 1 / 1.05)));
      else { r.n = Math.max(1, Math.min(40, r.n + (up ? 1 : -1))); r.skip = (r.skip || []).filter((s) => s < r.n); }
    } else if (k.startsWith("seat:")) {
      const x = doc.seats.find((x) => x.id === k.slice(5));
      x.s = Math.min(3, Math.max(0.2, x.s * (up ? 1.05 : 1 / 1.05)));
    } else return;
    render(false); save();
  }

  // drag a person from the list onto a seat
  function startPersonDrag(e, p) {
    e.preventDefault();
    const ghost = document.createElement("img");
    ghost.className = "ghost"; ghost.src = p.pic || testPic(0);
    document.body.appendChild(ghost);
    let over = null;
    const move = (ev) => {
      ghost.style.left = ev.clientX + "px"; ghost.style.top = ev.clientY + "px";
      const seat = document.elementsFromPoint(ev.clientX, ev.clientY).find((t) => t.dataset && t.dataset.seat) || null;
      if (over && over !== seat) over.classList.remove("drop");
      over = seat; if (over) over.classList.add("drop");
    };
    move(e);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", () => {
      window.removeEventListener("pointermove", move);
      ghost.remove();
      if (over) seatPerson(p.id, over.dataset.seat);
    }, { once: true });
  }

  // ---- actions ---------------------------------------------------------------------------------------------
  function delSelected() {
    if (!sel.size) return;
    remember();
    for (const k of sel) {
      if (k.startsWith("row:")) {
        const id = k.slice(4);
        doc.rows = doc.rows.filter((r) => r.id !== id);
        doc.seats = doc.seats.filter((x) => !x.id.startsWith(id + "."));
      } else if (k.startsWith("seat:")) doc.seats = doc.seats.filter((x) => x.id !== k.slice(5));
      else if (k.startsWith("rseat:")) {
        const m = /^(.+)\.(\d+)$/.exec(k.slice(6)), r = doc.rows.find((r) => r.id === m[1]);
        if (r) r.skip = [...new Set([...(r.skip || []), Number(m[2])])];
      }
    }
    sel.clear(); render(false); save();
  }
  function addRow() {
    remember();
    const ys = doc.rows.map((r) => r.y);
    const y = ys.length ? Math.min(0.95, Math.max(...ys) + 0.1) : 0.75;
    const id = newId("r");
    doc.rows.push({ id, y, x0: 0.15, x1: 0.85, n: 5, s: 1, skip: [] });
    sel = new Set(["row:" + id]);
    render(false); save();
  }
  function addSeat() {
    remember();
    const id = newId("s");
    doc.seats.push({ id, x: 0.5, y: 0.6, s: 1 });
    sel = new Set(["seat:" + id]);
    render(false); save();
  }

  // ---- toolbar + keys ------------------------------------------------------------------------------------
  function fillVenues() {
    const s = $("venue"); s.innerHTML = "";
    for (const n of data.venues) { const o = document.createElement("option"); o.value = o.textContent = n; s.appendChild(o); }
    if (data.venue) s.value = data.venue.name;
  }
  function syncToolbar() {
    if (!doc) return;
    $("seating").value = doc.seating; $("fill").value = doc.fill; $("spill").checked = !!doc.spill;
    $("joystick").checked = doc.joystick !== false;
  }
  $("venue").onchange = (e) => load(e.target.value);
  $("addRow").onclick = addRow; $("addSeat").onclick = addSeat;
  $("undo").onclick = undo; $("redo").onclick = redo; $("del").onclick = delSelected;
  $("seating").onchange = (e) => { remember(); doc.seating = e.target.value; render(false); save(); };
  $("fill").onchange = (e) => { remember(); doc.fill = e.target.value; render(false); save(); };
  $("spill").onchange = (e) => { remember(); doc.spill = e.target.checked; render(false); save(); };
  $("joystick").onchange = (e) => { remember(); doc.joystick = e.target.checked; render(false); save(); };
  $("preview").onchange = (e) => { previewMode = e.target.value; render(false); };
  window.addEventListener("keydown", (e) => {
    if (!doc || e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
    const k = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && k === "z" && !e.shiftKey) { e.preventDefault(); undo(); }
    else if ((e.ctrlKey || e.metaKey) && (k === "y" || (k === "z" && e.shiftKey))) { e.preventDefault(); redo(); }
    else if ((e.ctrlKey || e.metaKey) && k === "a") { e.preventDefault(); sel = new Set([...doc.rows.map((r) => "row:" + r.id), ...doc.seats.map((x) => "seat:" + x.id)]); render(false); }
    else if (k === "delete" || k === "backspace") { e.preventDefault(); delSelected(); }
    else if (k === "escape") { sel.clear(); render(false); }
    else if (k === "r" && !e.ctrlKey) addRow();
    else if (k === "s" && !e.ctrlKey) addSeat();
    else if (k.startsWith("arrow") && sel.size) {
      e.preventDefault();
      const st = e.shiftKey ? 0.02 : 0.004;
      if (!e.repeat) remember();
      moveSel(k === "arrowleft" ? -st : k === "arrowright" ? st : 0, k === "arrowup" ? -st : k === "arrowdown" ? st : 0, false);
      render(false); save();
    }
  });
  window.addEventListener("resize", () => render(false));
  setInterval(refreshPeople, 3000);
  load(new URLSearchParams(location.search).get("venue")).catch((e) => {
    stage.innerHTML = `<div style="padding:20px;color:#ffb3b8">Couldn't reach Call Strip (${e.message}). Open the designer from the Venues tab.</div>`;
  });
})();
