// Call Venue page (v0.6.0): everyone as a paper cutout on a popsicle stick, in the seats of
// whichever venue the current OBS scene belongs to. Pictures come from Call Strip already
// baked (circle crop or custom art + white paper edge), so drawing is just moving images.
// ?venue=<name> forces a venue (preview). ?mock=N runs a fake call. ?fps shows the frame counter.
(() => {
  const q = new URLSearchParams(location.search);
  const FORCED = q.get("venue");
  const MOCK = q.get("mock") !== null;
  const DEFAULT_STICK = "assets/stick.png";

  const bgEl = document.getElementById("bg");
  const fgEl = document.getElementById("fg");
  const stage = document.getElementById("puppets");
  const world = document.getElementById("world");
  // venue size = the OBS canvas shape, fitted inside the page (same as the designer draws it)
  let canvas = [1920, 1080];
  let WW = 1920, WH = 1080;
  function fitWorld() {
    const k = Math.min(window.innerWidth / canvas[0], window.innerHeight / canvas[1]);
    WW = Math.round(canvas[0] * k); WH = Math.round(canvas[1] * k);
    Object.assign(world.style, { width: WW + "px", height: WH + "px",
      left: Math.round((window.innerWidth - WW) / 2) + "px", top: Math.round((window.innerHeight - WH) / 2) + "px" });
  }

  let st = {
    show_self: true, hop_mode: "bounce", hop_height: 0.1, hop_ms: 340,
    float_px: 6, sway_deg: 2, float_s: 3.2,
    turn_mode: "seated", turn_min_ms: 500, turn_near: 0, turn_deg: 32, turn_linger_ms: 1600,
    move_ms: 900, carry_lift: 0.35, enter_from: "below",
    stick_len: 0.75, stick_thick: 1, stick_image: "",
    name_mode: "off", name_size: 22, show_fps: false,
  };
  const BASE_LOOK = { scale: 1, zoom: 1, fx: 0.5, fy: 0.5 };
  let looks = { default: { ...BASE_LOOK }, self: { ...BASE_LOOK }, people: {} };
  let venues = {};
  let activeName = null;
  let speaking = new Set();
  let motion = {};
  let mics = {};
  let stageSt = { calm: false, spotlight: "", afk: [] };   // calm mode, spotlight, who's AFK                  // id -> mic bounce level 0..1 (only people using mic bounce)                // id -> their own motion (multipliers; overrides already applied)
  const talkSince = new Map();   // id -> when they started talking (this stretch)
  const lastHeard = new Map();   // id -> last time they counted as a talker
  const P = new Map();           // id -> puppet
  let sticks = {};               // id -> [x, y] from the remote's joystick (-1..1)
  let lastHammer = 0;
  let lastFxT = 0, lastSfxT = 0;  // newest fun effect / sound already handled (by time: survives app restarts)
  let ovationUntil = 0;
  let lastEvent = 0;             // newest event already shown (join/leave bubbles)
  const OPENED = Date.now() / 1000 - 2;
  let shown = { bg: "", fg: "", layers: "" };
  let stickRatio = 40 / 888;     // width / height of the stick picture

  // stacking: row layer i sits at (i+1)*ZL; a puppet behind layer i sits at i*ZL + its height on
  // screen, one in front of every layer at layerCount*ZL + height
  const ZL = 100000;
  let layerCount = 0;
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, Number.isFinite(v) ? v : (lo + hi) / 2));
  const num = (v, d) => (Number.isFinite(Number(v)) ? Number(v) : d);
  const ease = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
  const unit = () => WH / 1080;   // settings are in px at 1080p
  // same id -> same wobble on every page and phone
  const seeded = (id, n) => {
    let h = 2166136261;
    for (const c of `${id}:${n}`) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
    return ((h >>> 0) % 10000) / 10000;
  };

  function lookFor(p) {
    const own = p.isSelf ? looks.self : (looks.people || {})[p.id];
    const l = { ...BASE_LOOK, ...(looks.default || {}), ...(own || {}) };
    return {
      scale: clamp(Number(l.scale) || 1, 0.25, 4),
      zoom: clamp(Number(l.zoom) || 1, 1, 6),
      fx: clamp(Number(l.fx), 0, 1),
      fy: clamp(Number(l.fy), 0, 1),
    };
  }

  // ---- stick picture --------------------------------------------------------------------
  let stickSrc = "";
  function stickUrl() { return st.stick_image || DEFAULT_STICK; }
  function loadStick() {
    const url = stickUrl();
    if (url === stickSrc) return;
    stickSrc = url;
    const im = new Image();
    im.onload = () => {
      if (im.naturalHeight) stickRatio = im.naturalWidth / im.naturalHeight;
      for (const p of P.values()) { p.stick.src = url; p.drawnSize = -1; }
    };
    im.src = url;
  }

  // ---- puppets -------------------------------------------------------------------------------
  function make(m) {
    const el = document.createElement("div");
    el.className = "puppet";
    const stick = document.createElement("img");
    stick.className = "stick";
    stick.src = stickUrl();
    const card = document.createElement("div");
    card.className = "card";
    const view = document.createElement("div");
    view.className = "view";
    const L = CBLayers.make(view, card);
    const pic = L.art, talk = L.artT;
    // muted/deafened badge: on the card (turns with it) but outside the view, so zoom/focus never crop it
    const badge = document.createElement("img");
    badge.className = "badge";
    card.append(view, badge);
    const label = document.createElement("div");
    label.className = "name";
    el.append(stick, card, label);
    el.style.visibility = "hidden";
    stage.appendChild(el);
    const id = String(m.id);
    const p = {
      id, el, stick, card, view, pic, talk, badge, L, badgeUrl: "", label, isSelf: !!m.is_self, demo: !!m.demo,
      name: "", picUrl: "", talkUrl: "", ready: false, pendingTo: null,
      x: 0, y: 0, size: 0, from: null, to: null, t0: 0, dur: 1, lift: 0,
      ph: [seeded(id, 1) * 6.28, seeded(id, 2) * 6.28, seeded(id, 3) * 6.28], rate: 0.85 + seeded(id, 4) * 0.3,
      jx: 0, jy: 0, hop: -1, talking: false, showingTalk: false, angle: 0, leaving: false, drawnSize: -1, seat: 0,
      last: { el: "", card: "", z: "" },
    };
    pic.onload = () => {
      if (!p.ready) {
        p.ready = true;
        p.el.style.visibility = "";
        if (p.pendingTo) { moveTo(p, p.pendingTo, "enter"); p.pendingTo = null; }
      }
    };
    return p;
  }

  // deafened > muted > idle for the resting picture; talking swaps in on top
  function restingPic(m) {
    if (m.deafened && m.pic_deaf) return m.pic_deaf;
    if (m.muted && m.pic_mute) return m.pic_mute;
    return m.pic || "";
  }

  function setPics(p, m) {
    const talk = m.art ? (m.art_talk || "") : (m.pic_talk || "");
    const badge = (m.deafened && m.badge_deaf) || (!m.deafened && m.muted && m.badge_mute) || "";
    if (badge !== p.badgeUrl) {
      p.badgeUrl = badge;
      if (badge) p.badge.src = badge;
      p.card.classList.toggle("has-badge", !!badge);
    }
    if (MOCK && !restingPic(m) && m.demo) {
      if (p.picUrl !== "mock") { p.picUrl = "mock"; p.pic.src = mockPic(p.id, m.name); p.pic.style.display = ""; }
    } else {
      p.picUrl = CBLayers.set(p.L, m);
    }
    p.talkUrl = talk;
  }

  function offstage(x, y, size) {
    const W = WW, H = WH;
    const full = size * (1 + num(st.stick_len, 0.75));
    if (st.enter_from === "right") return { x: W + size, y, size };
    if (st.enter_from === "left") return { x: -size, y, size };
    return { x, y: H + full + 20, size };
  }

  function moveTo(p, to, kind) {
    const now = performance.now();
    if (kind === "enter") {
      p.from = offstage(to.x, to.y, to.size);
      Object.assign(p, p.from);
    } else {
      p.from = { x: p.x, y: p.y, size: p.size };
    }
    p.to = to;
    p.t0 = now;
    p.dur = Math.max(1, num(st.move_ms, 900)) * (kind === "leave" ? 0.8 : 1);
    const dist = Math.hypot(to.x - p.from.x, to.y - p.from.y);
    p.lift = kind === "move" && dist > 4
      ? num(st.carry_lift, 0.35) * to.size * Math.min(1, dist / (WW * 0.25)) : 0;
  }

  function leave(p) {
    if (p.leaving) return;
    p.leaving = true;
    if (!p.ready) { p.removeAt = 0; return; }
    moveTo(p, offstage(p.x, p.y, p.size), "leave");
    p.removeAt = performance.now() + p.dur + 50;
  }

  // ---- state -> targets ---------------------------------------------------------------------
  function current() {
    const name = FORCED || activeName;
    return name && venues[name] ? { name, ...venues[name] } : null;
  }

  function setMedia(box, url, kind, key) {
    if (shown[key] === url) return;
    shown[key] = url;
    box.textContent = "";
    if (!url) return;
    const el = document.createElement(kind === "video" ? "video" : "img");
    el.src = url;
    if (kind === "video") { el.autoplay = true; el.loop = true; el.muted = true; el.playsInline = true; }
    box.appendChild(el);
  }

  // row layers live among the puppets: z-index = their line, puppets' z-index = their seat height
  function setLayers(v) {
    const H = WH;
    const layers = (v && v.layers) || [];
    const key = JSON.stringify(layers) + "|" + H;
    if (key === shown.layers) return;
    shown.layers = key;
    stage.querySelectorAll(".rowlayer").forEach((el) => el.remove());
    for (const l of layers) {
      if (!l.url) continue;
      const el = document.createElement(l.kind === "video" ? "video" : "img");
      el.className = "rowlayer";
      el.src = l.url;
      if (l.kind === "video") { el.autoplay = true; el.loop = true; el.muted = true; el.playsInline = true; }
      el.style.zIndex = String((layers.indexOf(l) + 1) * ZL);
      stage.appendChild(el);
    }
  }

  function apply() {
    loadStick();
    const v = current();
    setMedia(bgEl, v ? v.bg || "" : "", v && v.bg_kind, "bg");
    setMedia(fgEl, v ? v.fg || "" : "", v && v.fg_kind, "fg");
    setLayers(v);
    layerCount = v && v.layers ? v.layers.length : 0;
    const W = WW, H = WH;
    let list = v ? v.puppets || [] : [];
    if (!st.show_self) list = list.filter((m) => !m.is_self);
    const want = new Set(list.map((m) => String(m.id)));
    for (const p of P.values()) if (!want.has(p.id)) leave(p);
    for (const m of list) {
      const id = String(m.id);
      let p = P.get(id);
      const fresh = !p;
      if (!p) { p = make(m); P.set(id, p); }
      p.isSelf = !!m.is_self;
      if (p.name !== (m.name || "")) { p.name = m.name || ""; p.label.textContent = p.name; }
      setPics(p, m);
      p.look = lookFor(p);
      const size = num(v.size, 240) * unit() * num(m.s, 1) * p.look.scale;
      const to = { x: num(m.x, 0.5) * W, y: num(m.y, 0.8) * H, size };
      p.seat = m.seat || 0;
      p.behind = Number.isInteger(m.behind) && m.behind < layerCount ? m.behind : null;
      if (!p.ready) { p.pendingTo = to; p.leaving = false; continue; }
      const same = p.to && !p.leaving && Math.abs(p.to.x - to.x) < 0.5 && Math.abs(p.to.y - to.y) < 0.5
        && Math.abs(p.to.size - to.size) < 0.5;
      if (fresh || p.leaving) {
        p.leaving = false;
        moveTo(p, to, p.y > H ? "enter" : "move");
      } else if (!same) {
        const far = Math.hypot(to.x - p.x, to.y - p.y) > to.size * 0.6;
        moveTo(p, to, far ? "move" : "nudge");
      }
    }
    for (const p of P.values()) p.drawnSize = -1;
  }

  // ---- who's worth turning toward -------------------------------------------------------------
  function talkers(now) {
    const mode = st.turn_mode || "seated";
    if (mode === "off") return { now: [], recent: [] };
    const minMs = num(st.turn_min_ms, 500);
    const linger = num(st.turn_linger_ms, 1600);
    const ok = (id) => {
      const p = P.get(id);
      return p && p.ready && !p.leaving && (mode !== "seated" || p.seat > 0);
    };
    const live = [];
    for (const id of speaking) {
      if (ok(id) && now - (talkSince.get(id) || now) >= minMs) { live.push(id); lastHeard.set(id, now); }
    }
    const recent = [];
    for (const [id, at] of lastHeard) {
      if (now - at > linger * 2) lastHeard.delete(id);
      else if (now - at < linger && ok(id)) recent.push(id);
    }
    return { now: live, recent };
  }

  // ---- every frame -------------------------------------------------------------------------------
  let last = performance.now();
  const fps = { el: null, frames: 0, work: 0, since: performance.now() };
  function frame(now) {
    const t0 = performance.now();
    const dt = Math.min(100, now - last);
    last = now;
    const W = WW;
    const u = unit();
    const clock = Date.now() / 1000;
    const tk = talkers(now);
    const cv = current();
    const joyOn = !cv || cv.joystick !== false;
    const near = num(st.turn_near, 0) * W;

    for (const [id, p] of P) {
      if (p.leaving && now >= p.removeAt) { p.el.remove(); P.delete(id); continue; }
      if (!p.ready) continue;
      if (p.to) {
        const k = clamp((now - p.t0) / p.dur, 0, 1);
        const e = p.lift || p.leaving ? ease(k) : 1 - Math.pow(1 - k, 3);
        p.x = p.from.x + (p.to.x - p.from.x) * e;
        p.y = p.from.y + (p.to.y - p.from.y) * e - Math.sin(Math.PI * k) * p.lift;
        p.size = p.from.size + (p.to.size - p.from.size) * e;
      }
      const size = p.size;
      const t = clock * p.rate;
      const w = (2 * Math.PI) / Math.max(0.5, num(st.float_s, 3.2));
      const mv = motion[id] || {};
      const fp = num(st.float_px, 6) * u * num(mv.float, 1);
      const bob = Math.sin(t * w + p.ph[0]) * fp;
      const drift = Math.sin(t * w * 0.53 + p.ph[1]) * fp * 0.6;
      const sway = Math.sin(t * w * 0.71 + p.ph[2]) * num(st.sway_deg, 2) * num(mv.sway, 1);

      const talking = speaking.has(id) && !p.leaving;
      // AFK droop: slump over and snooze until they talk again
      const afk = !talking && stageSt.afk.includes(id) && !p.leaving;
      p.droop = (p.droop || 0) + ((afk ? 1 : 0) - (p.droop || 0)) * (1 - Math.exp(-dt / 600));
      if (afk && now - (p.zzzAt || 0) > 2600) { p.zzzAt = now; pop("💤", p.x + p.size * 0.3, p.y - p.size * 0.9, p.size * 0.22, 2200, 0.5); }
      const dim = stageSt.spotlight && stageSt.spotlight !== id ? "0.4" : "";
      if (dim !== (p.last.op || "")) { p.el.style.opacity = dim; p.last.op = dim; }
      const mode = mv.hop && mv.hop !== "default" ? mv.hop : st.hop_mode;
      if (mode !== "off" && talking && !p.talking && p.hop < 0) p.hop = 0;
      if (mode === "bounce" && talking && p.hop < 0) p.hop = 0;
      if (now < ovationUntil && p.hop < 0 && Math.random() < dt / 260) p.hop = 0;
      p.talking = talking;
      CBLayers.speak(p.L, talking);
      if (!!p.talkUrl && talking !== p.showingTalk) {
        p.showingTalk = talking;
        p.view.classList.toggle("talking", talking);
      }
      let hopY = 0;
      if (id in mics && !p.leaving) {
        // mic bounce: height follows how loud they are, smoothed (fast up, slower down)
        const lv = num(mics[id], 0);
        p.mic = (p.mic || 0) + (lv - (p.mic || 0)) * (1 - Math.exp(-dt / (lv > (p.mic || 0) ? 45 : 140)));
        p.hop = -1;
        hopY = Math.min(1, p.mic * 1.6) * num(st.hop_height, 0.1) * num(mv.hop_h, 1) * size * 1.4;
      } else if (p.hop >= 0) {
        p.hop += dt / Math.max(80, num(st.hop_ms, 340));
        if (p.hop >= 1) p.hop = mode === "bounce" && talking ? p.hop - 1 : -1;
        if (p.hop >= 0) hopY = Math.sin(Math.PI * p.hop) * num(st.hop_height, 0.1) * num(mv.hop_h, 1) * size * (now < ovationUntil ? 2.2 : 1);
      }
      // fun: a trip over to someone (poke / high-five) and a wobble when hit
      let ax = 0, ay = 0, aw = 0;
      if (p.act) {
        const k = (now - p.act.t0) / p.act.dur;
        if (k >= 1) p.act = null;
        else {
          const out = 0.45, hold = 0.6;
          const e = k < out ? ease(k / out) : k < hold ? 1 : 1 - ease((k - hold) / (1 - hold));
          ax = p.act.dx * e;
          ay = p.act.dy * e + (k < out ? Math.sin(Math.PI * k / out) * p.act.lift : 0);
        }
      }
      if (p.wob) {
        const k = (now - p.wob.t0) / 800;
        if (k >= 1) p.wob = null;
        else aw = Math.sin(k * Math.PI * 7) * (1 - k) * p.wob.amp;
      }

      // turn toward talkers (not themselves; talkers face each other)
      let target = 0;
      if (!p.leaving && mv.turn !== false) {
        const usable = (ids) => ids.filter((o) => o !== id && (!near || Math.abs(P.get(o).x - p.x) <= near));
        let focus = usable(tk.now);
        if (!focus.length && !talking) focus = usable(tk.recent);
        if (focus.length) {
          const fx = focus.reduce((a, o) => a + P.get(o).x, 0) / focus.length;
          const dx = fx - p.x;
          target = Math.sign(dx) * Math.min(1, Math.abs(dx) / (W * 0.22)) * num(st.turn_deg, 32);
        }
      }
      p.angle += (target - p.angle) * (1 - Math.exp(-dt / 140));
      if (Math.abs(target - p.angle) < 0.05) p.angle = target;

      // joystick: follow the phone quickly, spring back when they let go
      const js = joyOn && sticks[id] ? sticks[id] : [0, 0];
      const kj = 1 - Math.exp(-dt / 70);
      p.jx += (js[0] - p.jx) * kj; p.jy += (js[1] - p.jy) * kj;
      if (Math.abs(p.jx) < 0.001 && Math.abs(p.jy) < 0.001) { p.jx = 0; p.jy = 0; }
      const reach = num(st.joystick_range, 0.6) * size;
      const dr = p.droop || 0;
      draw(p, size, bob * (1 - dr * 0.7) + hopY + ay + p.jy * reach * num(st.joystick_up, 1.3) - dr * size * 0.14,
           drift + ax + p.jx * reach, sway * (1 - dr * 0.7) + aw + p.jx * 14 + dr * 17);
    }
    fps.frames++;
    fps.work += performance.now() - t0;
    if (st.show_fps || q.get("fps") !== null) showFps(now);
    else if (fps.el) { fps.el.remove(); fps.el = null; }
    requestAnimationFrame(frame);
  }

  function showFps(now) {
    if (!fps.el) {
      fps.el = document.createElement("div");
      fps.el.className = "fps";
      document.body.appendChild(fps.el);
    }
    if (now - fps.since >= 1000) {
      const secs = (now - fps.since) / 1000;
      let shown = 0;
      for (const p of P.values()) if (p.ready && !p.leaving) shown++;
      fps.el.textContent = `${Math.round(fps.frames / secs)} fps · ${(fps.work / Math.max(1, fps.frames)).toFixed(2)} ms/frame · ${shown} puppets`;
      fps.frames = 0; fps.work = 0; fps.since = now;
    }
  }

  function draw(p, size, up, drift, sway) {
    const stickLen = num(st.stick_len, 0.75) * size;
    const total = size + stickLen;
    if (Math.abs(p.drawnSize - size) > 0.25) {
      p.drawnSize = size;
      p.el.style.width = `${size}px`;
      p.el.style.height = `${total}px`;
      p.card.style.width = `${size}px`;
      p.card.style.height = `${size}px`;
      // stick keeps its picture's proportions; it starts behind the card and runs down
      const sh = stickLen + size * 0.45;
      const sw = Math.max(2, sh * stickRatio * num(st.stick_thick, 1));
      p.stick.style.width = `${sw}px`;
      p.stick.style.height = `${sh}px`;
      p.stick.style.marginLeft = `${-sw / 2}px`;
      p.stick.style.top = `${size * 0.55}px`;
      const look = p.look || BASE_LOOK;
      const k = look.zoom;
      const span = size * k;
      const ox = clamp(size / 2 - look.fx * span, size - span, 0);
      const oy = clamp(size / 2 - look.fy * span, size - span, 0);
      const inner = `translate(${ox.toFixed(1)}px, ${oy.toFixed(1)}px)`;
      for (const im of p.L.imgs) {
        im.style.width = `${span}px`;
        im.style.height = `${span}px`;
        im.style.transform = inner;
      }
      const nm = st.name_mode;
      p.label.style.display = nm === "off" || !p.name ? "none" : "";
      if (nm !== "off") {
        const fs = num(st.name_size, 22) * unit() * clamp(size / 240, 0.5, 1.6);
        p.label.style.fontSize = `${fs}px`;
        p.label.style.lineHeight = `${fs * 1.45}px`;
        p.label.style.top = nm === "above" ? `${-fs * 1.7}px` : `${size + fs * 0.25}px`;
      }
      p.card.style.transformOrigin = "50% 50%";
    }
    // one transform for position + hand motion (pivot = bottom of the stick), one for the turn
    const elT = `translate(${(p.x - size / 2 + drift).toFixed(1)}px, ${(p.y - size - up).toFixed(1)}px) rotate(${sway.toFixed(2)}deg)`;
    if (elT !== p.last.el) { p.el.style.transform = elT; p.last.el = elT; }
    const cardT = Math.abs(p.angle) < 0.05 ? "none"
      : `perspective(${(size * 3).toFixed(0)}px) rotateY(${p.angle.toFixed(1)}deg)`;
    if (cardT !== p.last.card) { p.card.style.transform = cardT; p.last.card = cardT; }
    const z = String((p.behind === null || p.behind === undefined ? layerCount : p.behind) * ZL + Math.max(0, Math.round(p.y)));
    if (z !== p.last.z) { p.el.style.zIndex = z; p.last.z = z; }
  }

  // ---- incoming state ----------------------------------------------------------------------------
  function onState(s) {
    if (s.looks) looks = { ...looks, ...s.looks };
    if (s.venue_cfg) {
      st = { ...st, ...s.venue_cfg };
      if (Array.isArray(st.canvas) && st.canvas[0] > 0 && st.canvas[1] > 0
          && (st.canvas[0] !== canvas[0] || st.canvas[1] !== canvas[1])) {
        canvas = st.canvas; fitWorld(); shown.layers = "";
      }
    }
    if (s.venues) venues = s.venues;
    if ("venue_active" in s) activeName = s.venue_active;
    if (s.speaking) {
      const now = performance.now();
      const next = new Set(s.speaking.map(String));
      for (const id of next) if (!speaking.has(id)) talkSince.set(id, now);
      for (const id of speaking) if (!next.has(id)) talkSince.delete(id);
      speaking = next;
    }
    if (s.sticks) sticks = s.sticks;
    if (s.motion) motion = s.motion;
    if (s.mics) mics = s.mics;
    if (s.stage) stageSt = { ...stageSt, ...s.stage };
    if (s.fx) {
      for (const f of s.fx) {
        if (!f.t || f.t <= lastFxT) continue;
        lastFxT = f.t;
        if (f.t >= OPENED) runFx(f);
      }
    }
    if (s.sfx && s.sfx.t > lastSfxT) {
      lastSfxT = s.sfx.t;
      if (st.sfx_stream && s.sfx.t >= OPENED) playSfx(s.sfx);
    }
    if (s.hammer && s.hammer.n !== lastHammer) {
      lastHammer = s.hammer.n;
      if (!s.hammer.t || s.hammer.t >= OPENED) smash(String(s.hammer.id));
    }
    if (s.events) {
      const evs = s.events;
      for (const e of evs) {
        const k = e.t || e.n;          // by time: numbers start over when Call Strip restarts
        if (k <= lastEvent) continue;
        lastEvent = k;
        if (e.t && e.t < OPENED) continue;   // happened before this page opened
        if (e.kind === "join" || e.kind === "leave") bubble(e);
      }
    }
    if (s.looks || s.venue_cfg || s.venues || "venue_active" in s) apply();
  }

  // ---- fun: reactions, poke / high-five, throws, ovation ------------------------------------------
  const live = (id) => { const p = P.get(String(id || "")); return p && p.ready && !p.leaving ? p : null; };
  const headOf = (p) => ({ x: p.x, y: p.y - p.size * 0.62 });

  function pop(text, x, y, sz, ms = 1500, rise = 0.6) {
    const d = document.createElement("div");
    d.className = "fxpop"; d.textContent = text;
    d.style.fontSize = `${sz}px`; d.style.left = `${x}px`; d.style.top = `${y}px`;
    world.appendChild(d);
    d.animate([
      { transform: "translate(-50%,-50%) scale(.4)", opacity: 0 },
      { transform: "translate(-50%,-60%) scale(1.15)", opacity: 1, offset: 0.15 },
      { transform: `translate(-50%,${-50 - rise * 160}%) scale(1)`, opacity: 0 },
    ], { duration: ms, easing: "ease-out", fill: "forwards" }).onfinish = () => d.remove();
  }

  // a cardboard sign held up over their puppet for a few seconds
  function holdSign(f) {
    const p = live(f.from);
    if (!p) return;
    if (p.sign) p.sign.remove();
    const d = document.createElement("div");
    d.className = "sign";
    d.textContent = f.text;
    d.style.fontSize = `${Math.max(12, p.size * 0.14)}px`;
    d.style.maxWidth = `${p.size * 1.6}px`;
    d.style.bottom = `${p.el.offsetHeight - p.size * 0.02}px`;
    p.el.appendChild(d);
    p.sign = d;
    d.animate([{ transform: "translate(-50%, 30%) rotate(-6deg)", opacity: 0 },
               { transform: "translate(-50%, 0) rotate(-2deg)", opacity: 1 }], { duration: 260, easing: "ease-out" });
    setTimeout(() => {
      if (p.sign !== d) return;
      d.animate([{ opacity: 1 }, { opacity: 0, transform: "translate(-50%, 20%)" }], { duration: 300 }).onfinish = () => d.remove();
      p.sign = null;
    }, Math.max(2000, num(f.ms, 10000)));
  }

  function wobble(p, amp = 12) { p.wob = { t0: performance.now(), amp }; }

  function itemEl(key, sz) {
    const it = (st.items || {})[key] || {};
    const d = document.createElement("div");
    d.className = "proj";
    d.style.width = `${sz}px`; d.style.height = `${sz}px`;
    if (it.pic) { const im = document.createElement("img"); im.src = it.pic; d.appendChild(im); }
    else if (it.emoji) { const e = document.createElement("span"); e.textContent = it.emoji; e.style.fontSize = `${sz * 0.85}px`; d.appendChild(e); }
    else { const b = document.createElement("i"); b.className = "blob"; b.style.background = it.blob || "#eee"; d.appendChild(b); }
    return d;
  }

  function splatOn(p, key) {
    const it = (st.items || {})[key] || {};
    const s = document.createElement("div");
    s.className = "stuck";
    const sz = p.size * 0.42;
    s.style.width = `${sz}px`; s.style.height = `${sz}px`;
    s.style.left = `${p.size * (0.25 + Math.random() * 0.5) - sz / 2}px`;
    s.style.top = `${p.size * (0.2 + Math.random() * 0.45) - sz / 2}px`;
    if (it.splat) { const im = document.createElement("img"); im.src = it.splat; s.appendChild(im); }
    else { const b = document.createElement("i"); b.className = "blob splat"; b.style.background = it.blob || "#eee"; s.appendChild(b); }
    p.card.appendChild(s);
    s.animate([{ transform: "scale(.3)", opacity: 1 }, { transform: "scale(1.1)", opacity: 1, offset: 0.08 },
               { transform: "scale(1) translateY(0)", opacity: 1, offset: 0.6 },
               { transform: "scale(1) translateY(30%)", opacity: 0 }], { duration: 3200, fill: "forwards" })
      .onfinish = () => s.remove();
  }

  function runFx(f) {
    if (!current()) return;
    if (stageSt.calm) return;
    if (f.kind === "sign") { holdSign(f); return; }
    const u = unit();
    if (f.kind === "react") {
      const p = live(f.from);
      if (p) pop(f.emoji, p.x + (Math.random() - 0.5) * p.size * 0.3, p.y - p.size * 1.05, p.size * 0.32);
    } else if (f.kind === "poke" || f.kind === "high5" || f.kind === "hug" || f.kind === "kiss") {
      const a = live(f.from), b = live(f.to);
      const contact = num(st.contact_ms, 450);
      if (a && b) {
        const side = Math.sign(a.x - b.x) || 1;
        const now = performance.now();
        if (f.kind === "poke") {
          a.act = { t0: now, dur: contact / 0.45, dx: b.x - a.x + side * b.size * 0.55, dy: b.y - a.y, lift: a.size * 0.35 };
        } else {
          // high-five / hug / kiss: both meet in the middle (closer for hugs and kisses, and they stay a bit)
          const mid = (a.x + b.x) / 2;
          const gap = f.kind === "high5" ? 0.32 : f.kind === "hug" ? 0.12 : 0.2;
          const dur = contact / 0.45 * (f.kind === "high5" ? 1 : 1.9);
          a.act = { t0: now, dur, dx: mid - a.x + side * a.size * gap, dy: (b.y - a.y) / 2, lift: a.size * 0.3 };
          b.act = { t0: now, dur, dx: mid - b.x - side * b.size * gap, dy: (a.y - b.y) / 2, lift: b.size * 0.3 };
        }
      }
      setTimeout(() => {
        const bb = live(f.to);
        if (!bb) return;
        if (f.kind === "poke") { wobble(bb, 16); pop("👉", bb.x + (a ? Math.sign(a.x - bb.x) || 1 : 1) * bb.size * 0.45, headOf(bb).y, bb.size * 0.3, 900, 0.2); }
        else {
          const aa = live(f.from);
          const x = aa ? (aa.x + bb.x) / 2 : bb.x;
          if (f.kind === "high5") {
            pop("✋", x, headOf(bb).y - bb.size * 0.2, bb.size * 0.45, 900, 0.3);
            wobble(bb, 8); if (aa) wobble(aa, 8);
          } else if (f.kind === "hug") {
            pop("🤗", x, headOf(bb).y - bb.size * 0.3, bb.size * 0.45, 1400, 0.3);
            for (let i = 0; i < 3; i++) setTimeout(() => pop("💛", x + (Math.random() - 0.5) * bb.size * 0.6, headOf(bb).y - bb.size * 0.2, bb.size * 0.22, 1200, 0.9), 150 + i * 160);
          } else {
            pop("💋", x, headOf(bb).y - bb.size * 0.1, bb.size * 0.32, 1100, 0.25);
            for (let i = 0; i < 5; i++) setTimeout(() => pop("❤️", x + (Math.random() - 0.5) * bb.size * 0.7, headOf(bb).y - bb.size * 0.25, bb.size * (0.16 + Math.random() * 0.12), 1500, 1.1), 120 + i * 130);
          }
        }
      }, b ? contact : 0);
    } else if (f.kind === "throw") {
      throwIt(f);
    } else if (f.kind === "ovation") {
      ovationUntil = performance.now() + 3600;
      for (let i = 0; i < 26; i++) {
        setTimeout(() => pop("👏", Math.random() * WW, WH * (0.75 + Math.random() * 0.2), 46 * u * (0.7 + Math.random() * 0.6), 1700, 1.6), i * 90);
      }
    }
  }

  function throwIt(f) {
    const it = (st.items || {})[f.item];
    if (!it) return;
    if (f.to === "cam") return;      // the Call Splats source (on top of the cam) draws those
    const a = live(f.from), toCam = false;
    const b = live(f.to);
    if (!b) return;
    const u = unit();
    const s0 = a ? headOf(a) : { x: WW * (0.2 + Math.random() * 0.6), y: WH + 60 * u };
    const sz = 70 * u * (a ? clamp(a.size / (240 * u), 0.6, 1.6) : 1);
    const end = toCam ? { x: clamp(s0.x + (Math.random() - 0.5) * WW * 0.3, WW * 0.15, WW * 0.85), y: WH * 0.38 } : headOf(b);
    const el = itemEl(f.item, sz);
    world.appendChild(el);
    const dist = Math.hypot(end.x - s0.x, end.y - s0.y);
    const glide = it.path === "glide";
    const arc = glide ? dist * 0.12 + 40 * u : dist * 0.35 + WH * 0.12;
    const frames = [], N = 18;
    const emojiPlane = glide && !it.pic;
    let prev = s0;
    for (let i = 0; i <= N; i++) {
      const k = i / N;
      const x = s0.x + (end.x - s0.x) * k;
      let y = s0.y + (end.y - s0.y) * k - arc * 4 * k * (1 - k);
      if (glide) y += Math.sin(k * Math.PI * 3) * 12 * u;
      const sc = toCam ? 1 + 4.5 * k * k : 1;
      let rot = glide ? Math.atan2(y - prev.y, x - prev.x) * 180 / Math.PI + (emojiPlane ? 45 : 0) : k * 540;
      if (i === 0 && glide) rot = Math.atan2(end.y - s0.y - arc, end.x - s0.x) * 180 / Math.PI + (emojiPlane ? 45 : 0);
      frames.push({ transform: `translate(${x - sz / 2}px, ${y - sz / 2}px) rotate(${rot.toFixed(1)}deg) scale(${sc.toFixed(2)})`,
                    opacity: toCam && k > 0.85 ? 1 - (k - 0.85) / 0.15 : 1 });
      prev = { x, y };
    }
    const ms = num(st.flight_ms, 900);
    el.animate(frames, { duration: ms, easing: "linear", fill: "forwards" }).onfinish = () => {
      el.remove();
      if (toCam) return;
      const bb = live(f.to);
      if (!bb) return;
      if (it.hit === "splat") { wobble(bb, 14); splatOn(bb, f.item); }
      else if (it.hit === "catch") { bb.hop = 0; pop("❤️", bb.x, headOf(bb).y - bb.size * 0.3, bb.size * 0.3, 1200); }
      else { wobble(bb, 18); pop("💫", bb.x, bb.y - bb.size * 1.02, bb.size * 0.3, 1100, 0.15); }
    };
  }

  function playSfx(s) {
    for (const x of s.list || []) {
      setTimeout(() => {
        try {
          const a = new Audio(x.url);
          a.volume = clamp(num(s.volume, 0.8), 0, 1);
          a.play().catch(() => {});
        } catch (_) {}
      }, num(x.delay, 0));
    }
  }

  // ban hammer: swings down from the right onto the puppet's head, squashes it, then lifts away
  function smash(id) {
    const p = P.get(id);
    if (!p || !p.ready || p.leaving || st.ban_hammer === false || !current()) return;
    const L = p.size * 1.15 * num(st.hammer_size, 1);
    const top = p.y - p.size;
    const px = p.x + L * 0.8, py = top + L * 0.06;
    const h = document.createElement("div");
    h.className = "hammer";
    h.style.width = `${L}px`; h.style.height = `${L}px`;
    h.style.left = `${px - L / 2}px`; h.style.top = `${py - L}px`;
    if (st.hammer_image) {
      const im = document.createElement("img"); im.src = st.hammer_image; h.appendChild(im);
    } else {
      const g = document.createElement("span"); g.textContent = "\u{1F528}";
      g.style.fontSize = `${L * 0.8}px`; h.appendChild(g);
    }
    world.appendChild(h);
    const swing = h.animate([
      { transform: "rotate(25deg)", opacity: 0, offset: 0 },
      { transform: "rotate(42deg)", opacity: 1, offset: 0.25 },
      { transform: "rotate(46deg)", opacity: 1, offset: 0.42, easing: "cubic-bezier(.55,0,1,.6)" },
      { transform: "rotate(-80deg)", opacity: 1, offset: 0.52 },
      { transform: "rotate(-70deg)", opacity: 1, offset: 0.6 },
      { transform: "rotate(-74deg)", opacity: 1, offset: 0.85 },
      { transform: "rotate(-60deg)", opacity: 0, offset: 1 },
    ], { duration: 1300, fill: "forwards" });
    swing.onfinish = () => h.remove();
    setTimeout(() => {
      p.view.animate([
        { transform: "scale(1, 1)" },
        { transform: "scale(1.35, 0.3)", offset: 0.35 },
        { transform: "scale(1.25, 0.38)" },
      ], { duration: 260, fill: "forwards", easing: "ease-out" });
      p.view.style.transformOrigin = "50% 100%";
      p.badge.style.visibility = "hidden";
      world.animate([
        { transform: "translate(0,0)" }, { transform: `translate(${-6 * unit()}px, ${5 * unit()}px)` },
        { transform: `translate(${5 * unit()}px, ${-4 * unit()}px)` }, { transform: "translate(0,0)" },
      ], { duration: 240, composite: "add" });
      const boom = document.createElement("div");
      boom.className = "boom"; boom.textContent = "\u{1F4A5}";
      boom.style.fontSize = `${p.size * 0.55}px`;
      boom.style.left = `${p.x}px`; boom.style.top = `${top}px`;
      world.appendChild(boom);
      boom.animate([{ transform: "translate(-50%,-50%) scale(.3)", opacity: 1 },
                    { transform: "translate(-50%,-50%) scale(1.3)", opacity: 0 }], { duration: 500, fill: "forwards" })
        .onfinish = () => boom.remove();
    }, 1300 * 0.52);
  }

  // "X joined" / "X left": a speech bubble pops in at the side people enter from
  function bubble(e) {
    if (!current() || st.join_bubbles === false) return;
    const b = document.createElement("div");
    b.className = "bubble " + (st.enter_from || "below");
    b.style.fontSize = `${26 * unit()}px`;
    if (e.pic) { const im = document.createElement("img"); im.src = e.pic; b.appendChild(im); }
    const t = document.createElement("span"); t.textContent = e.text; b.appendChild(t);
    const p = P.get(String(e.id));
    const fx = p && p.ready ? p.x / WW : 0.5;
    if ((st.enter_from || "below") === "below") b.style.left = `${Math.min(88, Math.max(12, fx * 100))}%`;
    world.appendChild(b);
    requestAnimationFrame(() => b.classList.add("in"));
    setTimeout(() => { b.classList.remove("in"); b.classList.add("out"); }, 2800);
    setTimeout(() => b.remove(), 3400);
  }

  window.addEventListener("resize", () => { fitWorld(); shown.layers = ""; apply(); });
  fitWorld();
  requestAnimationFrame(frame);

  // ---- ?mock=N: a fake call, no app needed. &switch flips between two venues. -------------------
  function mockPic(id, name) {
    const c = document.createElement("canvas");
    c.width = c.height = 256;
    const g = c.getContext("2d");
    const n = parseInt(String(id).replace(/\D/g, ""), 10) || 0;
    g.fillStyle = "#fff";
    g.beginPath(); g.arc(128, 128, 126, 0, 7); g.fill();
    g.fillStyle = `hsl(${(n * 67) % 360} 65% 55%)`;
    g.beginPath(); g.arc(128, 128, 116, 0, 7); g.fill();
    g.fillStyle = "#fff";
    g.font = "bold 110px sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText(String(name || "").replace(/\D/g, "") || "?", 128, 134);
    return c.toDataURL();
  }
  if (MOCK) {
    const cap = Math.max(2, parseInt(q.get("mock"), 10) || 8);
    const rows = (n, y, s, x0, x1) => Array.from({ length: n }, (_, i) => ({ x: x0 + ((x1 - x0) * (i + 0.5)) / n, y, s }));
    const seatsA = [...rows(5, 0.62, 0.8, 0.1, 0.9), ...rows(4, 0.88, 1.05, 0.15, 0.85)];
    const seatsB = [{ x: 0.5, y: 0.55, s: 1.3 }, ...rows(6, 0.92, 0.85, 0.05, 0.95)];
    let useB = false;
    const people = [{ id: "me-0", name: "Me 0", demo: true, is_self: true }];
    let next = 1;
    const push = () => {
      const mk = (seats) => ({ size: 240, puppets: people.map((m, i) =>
        ({ ...m, ...(seats[i] || { x: (i + 1) / (people.length + 1), y: 0.97, s: 0.6 }), seat: seats[i] ? i + 1 : 0 })) });
      onState({ venues: { A: mk(seatsA), B: mk(seatsB) }, venue_active: useB ? "B" : "A" });
    };
    if (q.get("names")) st.name_mode = q.get("names");
    document.body.style.background = q.get("bg") === "0" ? "transparent" : "linear-gradient(#3b2a52, #1d1626 70%, #2b1f17)";
    push();
    setInterval(() => { if (people.length < cap) { people.push({ id: `demo-${next}`, name: `Test ${next}`, demo: true }); next++; push(); } }, 700);
    setInterval(() => {
      const ids = people.map((m) => m.id);
      const talk = new Set();
      if (Math.random() < 0.8) talk.add(ids[Math.floor(Math.random() * ids.length)]);
      if (Math.random() < 0.2) talk.add(ids[Math.floor(Math.random() * ids.length)]);
      onState({ speaking: [...talk] });
    }, 1300);
    if (q.get("switch") !== null) setInterval(() => { useB = !useB; push(); }, 5000);
    window.__setcfg = (c) => onState({ venue_cfg: c });
    window.__stick = (id, x, y) => onState({ sticks: { [id]: [x, y] } });
    window.__event = (e) => onState({ events: [e] });
    window.__fx = (f) => onState({ fx: [{ t: Date.now() / 1000 + Math.random() / 1000, ...f }] });
    window.__hammer = (id) => onState({ hammer: { n: Date.now(), id: String(id) } });
    window.__mock = { push, people, setB: (b) => { useB = b; push(); }, talk: (ids) => onState({ speaking: ids }) };
    return;
  }

  const es = new EventSource("/events");
  es.addEventListener("state", (e) => {
    try { onState(JSON.parse(e.data)); } catch (err) { console.error(err); }
  });
})();
