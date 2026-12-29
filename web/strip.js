// Call Strip page: one slot per person in this page's group, ordered by priority then join.
// Joins slide in from the right, leavers dip down, everyone else slides over.
// ?group=<name> picks the group (default main); each group is its own OBS browser source.
(() => {
  const NATIVE = 1000; // pictures are laid out on a 1000x1000 canvas, then scaled into the slot

  const stage = document.getElementById("stage");
  const GROUP = new URLSearchParams(location.search).get("group") || "main";
  const slots = new Map(); // id -> { el, view, inner, label, x, y, size, leaving, fresh, isSelf }
  let order = [];
  let cfg = {
    max_size: 220, gap: 16, padding: 16, align: "left",
    duration_ms: 650, overshoot: 1.25, show_self: true,
    name_mode: "off", name_size: 18, name_fit: "cut",
  };
  let baseCfg = { ...cfg };
  const BASE_LOOK = { scale: 1, zoom: 1, fx: 0.5, fy: 0.5 };
  let looks = { default: { ...BASE_LOOK }, self: { ...BASE_LOOK }, people: {} };

  // You use "self"; everyone else uses "default" plus any per-person override.
  function lookFor(id, s) {
    const base = { ...BASE_LOOK, ...(looks.default || {}) };
    const own = s && s.isSelf ? looks.self : (looks.people || {})[id];
    const l = { ...base, ...(own || {}) };
    return {
      scale: clamp(Number(l.scale) || 1, 0.25, 4),
      zoom: clamp(Number(l.zoom) || 1, 1, 6),
      fx: clamp(Number(l.fx), 0, 1),
      fy: clamp(Number(l.fy), 0, 1),
    };
  }

  function clamp(v, lo, hi) {
    return Math.min(hi, Math.max(lo, Number.isFinite(v) ? v : (lo + hi) / 2));
  }

  function applyConfig() {
    const root = document.documentElement.style;
    root.setProperty("--dur", `${cfg.duration_ms}ms`);
    const o = Math.max(1, Number(cfg.overshoot) || 1);
    root.setProperty("--ease", `cubic-bezier(.22, ${o}, .36, 1)`);
  }

  // slot (moves) > view (the visible square, crops) > inner (native 1000x1000, zoomed + shifted)
  //      > label (name, outside the crop)
  function makeSlot(m) {
    const el = document.createElement("div");
    el.className = "slot no-anim";
    const view = document.createElement("div");
    view.className = "view";
    const inner = document.createElement("div");
    inner.className = "inner";
    const L = CBLayers.make(inner, el);
    const pic = L.art, talk = L.artT;
    if (m.demo && !m.pic) {
      const d = document.createElement("div");
      d.className = "demo";
      const hue = (parseInt(String(m.id).replace(/\D/g, ""), 10) * 67) % 360;
      d.style.background = `hsl(${hue} 65% 55%)`;
      d.textContent = (m.name || "?").replace(/\D/g, "") || "?";
      inner.appendChild(d);
    }
    view.appendChild(inner);
    el.appendChild(view);
    // muted/deafened badge: sits on the slot, outside the view, so zoom/focus never crop it
    const badge = document.createElement("img");
    badge.className = "badge";
    el.appendChild(badge);
    const label = document.createElement("div");
    label.className = "name";
    el.appendChild(label);
    stage.appendChild(el);
    const s = { el, view, inner, label, pic, talk, badge, L, picUrl: "", talkUrl: "", badgeUrl: "",
      x: 0, y: 0, size: 0, leaving: false, fresh: true, isSelf: !!m.is_self };
    setName(s, m.name);
    setPics(s, m);
    return s;
  }

  // baked pictures from Callbox: art + edge layers (edge effects), or one flat picture
  function setPics(s, m) {
    const idle = CBLayers.set(s.L, m);
    const talk = s.L.hasTalk ? "talk" : "";
    const badge = (m.deafened && m.badge_deaf) || (!m.deafened && m.muted && m.badge_mute) || "";
    if (badge !== s.badgeUrl) {
      s.badgeUrl = badge;
      if (badge) s.badge.src = badge;
      s.el.classList.toggle("has-badge", !!badge);
    }
    if (idle !== s.picUrl) {
      s.picUrl = idle;
      if (idle) {
        const d = s.inner.querySelector(".demo");
        if (d) d.remove();
      }
    }
    if (talk !== s.talkUrl) {
      s.talkUrl = talk;
      s.view.classList.toggle("has-talk", !!talk);
    }
  }

  let speaking = new Set();
  let motion = {};
  let mics = {};
  let stageSt = { calm: false, spotlight: "", afk: [] }, lastFxT = 0;
  const OPENED = Date.now();
  function applyStage() {
    for (const [id, s] of slots) {
      s.el.classList.toggle("dim", !!stageSt.spotlight && stageSt.spotlight !== id);
      s.el.classList.toggle("afk", stageSt.afk.includes(id) && !speaking.has(id));
      s.el.style.setProperty("--zs", `${Math.max(12, (s.size || 100) * 0.2).toFixed(0)}px`);
    }
  }
  // reactions and touches (when no venue is showing, Fun works on the strip)
  function spop(text, x, y, sz, ms = 1400, rise = 0.6) {
    const d = document.createElement("div");
    d.className = "spop"; d.textContent = text;
    d.style.fontSize = `${sz}px`; d.style.left = `${x}px`; d.style.top = `${y}px`;
    stage.appendChild(d);
    d.animate([{ transform: "translate(-50%,-50%) scale(.4)", opacity: 0 },
               { transform: "translate(-50%,-60%) scale(1.15)", opacity: 1, offset: .15 },
               { transform: `translate(-50%,${-50 - rise * 160}%) scale(1)`, opacity: 0 }],
              { duration: ms, easing: "ease-out", fill: "forwards" }).onfinish = () => d.remove();
  }
  function nudge(s, dx, ms, hold = .25) {
    s.el.animate([{ transform: "translate(0,0)" }, { transform: `translate(${dx}px, -6%)`, offset: .4 },
                  { transform: `translate(${dx}px, 0)`, offset: .4 + hold }, { transform: "translate(0,0)" }],
                 { duration: ms, easing: "ease-in-out", composite: "add" });
  }
  function stripFx(f) {
    const a = slots.get(String(f.from)), b = slots.get(String(f.to));
    if (f.kind === "react") {
      if (a) spop(f.emoji, a.x + a.size * (0.3 + Math.random() * 0.4), a.y + a.size * 0.1, a.size * 0.3);
      return;
    }
    if (!a || !b || !["poke", "high5", "hug", "kiss"].includes(f.kind)) return;
    const side = Math.sign(b.x - a.x) || 1;
    const gap = Math.abs(b.x - a.x) - (a.size + b.size) / 2;
    const meet = f.kind === "poke" ? Math.max(0, gap + b.size * 0.15) : Math.max(0, gap / 2 + a.size * 0.05);
    const ms = f.kind === "poke" || f.kind === "high5" ? 1000 : 1800;
    nudge(a, side * meet, ms);
    if (f.kind !== "poke") nudge(b, -side * Math.max(0, gap / 2 + b.size * 0.05), ms);
    const mx = f.kind === "poke" ? b.x + b.size / 2 - side * b.size * 0.4 : (a.x + a.size / 2 + b.x + b.size / 2) / 2;
    setTimeout(() => {
      const sz = Math.min(a.size, b.size);
      if (f.kind === "poke") spop("👉", mx, b.y + b.size * 0.4, sz * 0.32, 900, .2);
      else if (f.kind === "high5") spop("✋", mx, b.y + b.size * 0.25, sz * 0.4, 900, .3);
      else if (f.kind === "hug") { spop("🤗", mx, b.y + b.size * 0.2, sz * 0.42, 1400, .3); for (let i = 0; i < 3; i++) setTimeout(() => spop("💛", mx + (Math.random() - .5) * sz * .6, b.y + b.size * .2, sz * .2, 1200, .9), 150 + i * 160); }
      else { spop("💋", mx, b.y + b.size * 0.3, sz * 0.3, 1100, .25); for (let i = 0; i < 5; i++) setTimeout(() => spop("❤️", mx + (Math.random() - .5) * sz * .7, b.y + b.size * .2, sz * (.15 + Math.random() * .1), 1500, 1.1), 120 + i * 130); }
    }, ms * 0.4);
  }

  function holdSign(f) {
    const s = slots.get(String(f.from));
    if (!s) return;
    if (s.sign) s.sign.remove();
    const d = document.createElement("div");
    d.className = "sign";
    d.textContent = f.text;
    s.el.appendChild(d);
    s.sign = d;
    setTimeout(() => { if (s.sign === d) { d.remove(); s.sign = null; } }, Math.max(2000, Number(f.ms) || 10000));
  }
  function applyMics() {
    for (const [id, s] of slots) {
      const on = id in mics && !s.leaving;
      s.view.classList.toggle("mic-live", on);
      const mv = motion[id] || {};
      const hh = mv.hop_h == null ? 1 : mv.hop_h;
      s.view.style.transform = on ? `translateY(${(-Math.min(1, (mics[id] || 0) * 1.6) * 10 * hh).toFixed(1)}%)` : "";
    }
  }
  // joystick from the remote (smaller moves than in venues); uses the separate CSS "translate"
  // property so it adds to the talking hop instead of replacing it
  let sticks = {}, stripJoy = true;
  function applySticks() {
    for (const [id, s] of slots) {
      const j = stripJoy && sticks[id] && !s.leaving ? sticks[id] : [0, 0];
      const r = (s.size || 100) * 0.25;
      s.view.style.translate = j[0] || j[1] ? `${(j[0] * r).toFixed(1)}px ${(-j[1] * r * 0.6).toFixed(1)}px` : "";
      s.badge.style.translate = s.view.style.translate;
    }
  }
  function applySpeaking() {
    for (const [id, s] of slots) {
      const on = speaking.has(id) && !s.leaving;
      const mv = motion[id] || {};
      s.view.classList.toggle("talking", on);
      s.view.classList.toggle("no-hop", mv.hop === "off");
      s.view.style.setProperty("--hh", mv.hop_h == null ? 1 : mv.hop_h);
      CBLayers.speak(s.L, on);
    }
    applyStage();
  }

  function setName(s, name) {
    s.name = name || "";
    s.label.textContent = s.name;
  }

  // width of a name tag (text + its side padding) at a given font size
  const meter = document.createElement("canvas").getContext("2d");
  const widthCache = new Map();
  function nameWidth(text, px) {
    if (!text) return 0;
    const key = text + "|" + px;
    if (!widthCache.has(key)) {
      meter.font = `600 ${px}px "Segoe UI", system-ui, sans-serif`;
      if (widthCache.size > 2000) widthCache.clear();
      widthCache.set(key, meter.measureText(text).width + 1.1 * px + 2);
    }
    return widthCache.get(key);
  }

  function leave(id, s) {
    s.leaving = true;
    s.el.classList.add("leaving");
    s.el.style.transform = `translate(${s.x}px, ${window.innerHeight + 20}px)`;
    setTimeout(() => {
      s.el.remove();
      if (slots.get(id) === s) slots.delete(id);
    }, cfg.duration_ms);
  }

  function place(s, x, y, size, look, nameH) {
    s.x = x; s.y = y; s.size = size;
    s.el.style.width = `${size}px`;
    s.el.style.height = `${size}px`;
    s.el.style.transform = `translate(${x}px, ${y}px)`;

    // crop: zoom in, then shift so the focus point sits in the middle without showing empty edges
    const k = (size / NATIVE) * look.zoom;
    const span = NATIVE * k;
    const ox = clamp(size / 2 - look.fx * span, size - span, 0);
    const oy = clamp(size / 2 - look.fy * span, size - span, 0);
    s.inner.style.transform = `translate(${ox}px, ${oy}px) scale(${k})`;

    // name tag: outside the crop, sized with the slot so crowded strips stay readable
    const mode = cfg.name_mode;
    s.label.style.display = mode === "off" ? "none" : "";
    if (mode !== "off") {
      // long names: cut (…), shrink the text, widen (layout made room), or spill over neighbors
      const fit = cfg.name_fit || "cut";
      let font = nameH * 0.72;
      if (fit === "shrink") {
        const w = nameWidth(s.name, font);
        if (w > size) font = Math.max(5, font * size / w);
      }
      s.label.style.maxWidth = fit === "cut" ? "100%" : "none";
      s.label.style.textOverflow = fit === "cut" ? "ellipsis" : "clip";
      s.label.style.overflow = fit === "cut" ? "hidden" : "visible";
      s.label.style.fontSize = `${font}px`;
      s.label.style.height = `${nameH}px`;
      s.label.style.lineHeight = `${nameH}px`;
      s.label.style.top = mode === "below" ? `${size + nameH * 0.15}px`
        : mode === "above" ? `${-nameH * 1.15}px`
        : `${size - nameH * 1.15}px`;
    }
  }

  function layout() {
    const W = window.innerWidth, H = window.innerHeight;
    const active = order.filter((id) => slots.has(id) && !slots.get(id).leaving);
    const n = active.length;
    const pad = Number(cfg.padding) || 0, gap = Number(cfg.gap) || 0;
    const lk = active.map((id) => lookFor(id, slots.get(id)));
    const scales = lk.map((l) => l.scale);
    const sumS = scales.reduce((a, b) => a + b, 0) || 1;
    const maxS = Math.max(1, ...scales);

    // names below/above take a row of their own; "over" sits on the image
    const nm = cfg.name_mode;
    const nameBase = Math.max(8, Number(cfg.name_size) || 18);
    const nameRow = nm === "below" || nm === "above" ? 1.3 : 0;

    // base = size of a 1x reactive. Shrink it until everyone fits across and the biggest fits tall.
    const maxBase = Number(cfg.max_size) || 220;
    // "widen": each slot claims at least its name's width (names scale with the reactives,
    // so measure once at full size and keep it as a fraction of the base)
    const widen = nm !== "off" && cfg.name_fit === "widen";
    const claims = scales.map((sc, i) => widen
      ? Math.max(sc, nameWidth(slots.get(active[i]).name, nameBase * 0.72) / maxBase)
      : sc);
    const sumC = claims.reduce((a, b) => a + b, 0) || 1;
    const fitW = n ? (W - 2 * pad - gap * (n - 1)) / sumC : Infinity;
    let base = Math.min(maxBase, fitW);
    // the name row shrinks with the reactives so a full strip doesn't clip names
    const fitH = (H - pad) / (maxS + nameRow * nameBase / maxBase);
    base = Math.max(8, Math.min(base, fitH));
    const nameH = nameBase * (base / maxBase);

    const sizes = scales.map((sc) => base * sc);
    const widths = claims.map((c) => base * c);
    const totalSizes = widths.reduce((a, b) => a + b, 0);
    const total = totalSizes + Math.max(0, n - 1) * gap;
    const below = nm === "below" ? nameH * 1.3 : 0;

    let x;
    const sp = (W - totalSizes) / (n + 1);
    if (cfg.align === "center") x = (W - total) / 2;
    else if (cfg.align === "even") x = sp;
    else x = pad;

    active.forEach((id, i) => {
      const size = sizes[i];
      const y = H - pad - below - size; // bottoms line up
      const s = slots.get(id);
      if (s.fresh) {
        // start just off the right edge, then let the transition carry it in
        place(s, W + gap + (widths[i] - size) / 2, y, size, lk[i], nameH);
        void s.el.offsetWidth;
        s.el.classList.remove("no-anim");
        s.fresh = false;
      }
      const sx = x + (widths[i] - size) / 2;   // centered in its claim (same spot unless widened)
      place(s, sx, y, size, lk[i], nameH);
      x += widths[i] + (cfg.align === "even" ? sp : gap);
    });
  }

  function applyRoster(r) {
    let members = (r && r.members) || [];
    if (!cfg.show_self) members = members.filter((m) => !m.is_self);
    const ids = members.map((m) => String(m.id));

    for (const [id, s] of slots) {
      if (!s.leaving && !ids.includes(id)) leave(id, s);
    }
    for (const m of members) {
      const id = String(m.id);
      const s = slots.get(id);
      if (!s || s.leaving) {
        if (s) s.el.remove();      // left and came back before the dip finished
        slots.set(id, makeSlot(m));
      } else {
        s.isSelf = !!m.is_self;     // nicknames can change mid-call
        setName(s, m.name);
        setPics(s, m);
      }
    }
    order = ids;
    applySpeaking();
    requestAnimationFrame(layout);
  }

  function onState(state) {
    if (state.config) baseCfg = { ...baseCfg, ...state.config };
    if (state.config || state.group_strip) {
      const own = (state.group_strip || {})[GROUP] || {};
      cfg = { ...baseCfg, ...own };
      applyConfig();
    }
    if (state.looks) looks = { ...looks, ...state.looks };
    if ("joystick_strip" in state) stripJoy = state.joystick_strip !== false;
    else if (state.venue_cfg) stripJoy = state.venue_cfg.joystick_strip !== false;
    if (state.sticks) { sticks = state.sticks; applySticks(); }
    if (state.motion) { motion = state.motion; applySpeaking(); }
    if (state.mics) { mics = state.mics; applyMics(); }
    if (state.stage) { stageSt = { ...stageSt, ...state.stage }; applyStage(); }
    if (state.fx) for (const f of state.fx) {
      if (!f.t || f.t <= lastFxT) continue;
      lastFxT = f.t;
      if (f.t * 1000 < OPENED || stageSt.calm) continue;
      if (f.kind === "sign") holdSign(f);
      else stripFx(f);
    }
    if (state.speaking) { speaking = new Set(state.speaking.map(String)); applySpeaking(); }
    if ((state.speaking || state.sticks || state.events || state.mics || state.stage || state.fx) && !state.lineups && !state.roster && !state.config) return;
    if (state.lineups) applyRoster({ members: state.lineups[GROUP] || [] });
    else if (state.roster) applyRoster(state.roster);
    else requestAnimationFrame(layout);
  }

  window.addEventListener("resize", () => requestAnimationFrame(layout));
  applyConfig();

  // ?mock=N runs a scripted call of up to N people with no app (for checking the motion on its own)
  const mockParam = new URLSearchParams(location.search).get("mock");
  if (mockParam !== null) {
    const cap = Math.max(3, parseInt(mockParam, 10) || 9);
    const q = new URLSearchParams(location.search);
    if (q.get("names")) cfg.name_mode = q.get("names");
    if (q.get("fit")) cfg.name_fit = q.get("fit");
    const longNames = q.get("long") !== null;
    looks.self = { ...looks.self, scale: Number(q.get("me")) || 1, zoom: Number(q.get("zoom")) || 1,
                   fx: Number(q.get("fx") ?? 0.5), fy: Number(q.get("fy") ?? 0.5) };
    const people = [{ id: "me-0", name: "Me 0", demo: true, is_self: true }];
    const push = () => onState({ roster: { members: people.slice() } });
    let next = 1;
    push();
    setInterval(() => {
      const growing = people.length < cap && (people.length < 3 || next < cap || Math.random() < 0.6);
      if (growing) {
        const nm = longNames && next % 2 ? `Test ${next} has a really long name` : `Test ${next}`;
        people.push({ id: `demo-${next}`, name: nm, demo: true });
        next++;
      } else {
        people.splice(1 + Math.floor(Math.random() * (people.length - 1)), 1);
      }
      push();
    }, 1400);
    return;
  }

  const es = new EventSource("/events"); // reconnects on its own if the app restarts
  es.addEventListener("state", (e) => {
    try { onState(JSON.parse(e.data)); } catch (err) { console.error(err); }
  });
})();
