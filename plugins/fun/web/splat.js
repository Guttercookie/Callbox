// Call Splats (v0.10.0): a full-canvas browser source on top of everything. Things thrown at the cam
// fly from the thrower's puppet to wherever the cam source is on screen (Call Strip asks OBS), then
// splat on it (stick, slide down, fade), bonk off it, or drop. ?mock throws at a pretend cam.
(() => {
  const q = new URLSearchParams(location.search);
  const box = document.getElementById("cam");
  const OPENED = Date.now() / 1000 - 2;
  let st = {}, lastT = 0;
  const num = (v, d) => (Number.isFinite(Number(v)) ? Number(v) : d);
  const W = () => box.clientWidth, H = () => box.clientHeight;
  const u = () => H() / 1080;

  function look(key, sz, cls) {
    const it = (st.items || {})[key] || {};
    const d = document.createElement("div");
    d.className = cls;
    d.style.width = `${sz}px`; d.style.height = `${sz}px`;
    const pic = cls === "mess" ? it.splat : it.pic;
    if (pic) { const im = document.createElement("img"); im.src = pic; d.appendChild(im); }
    else if (cls === "it" && it.emoji) { const e = document.createElement("span"); e.textContent = it.emoji; e.style.fontSize = `${sz * 0.85}px`; d.appendChild(e); }
    else {
      const b = document.createElement("i"); b.className = "blob"; b.style.background = it.blob || "#eee"; d.appendChild(b);
      if (cls === "mess") {
        for (let i = 0; i < 3; i++) {
          const dr = document.createElement("i"); dr.className = "drip";
          dr.style.background = it.blob || "#eee";
          dr.style.left = `${18 + i * 26 + Math.random() * 10}%`; dr.style.height = `${18 + Math.random() * 30}%`;
          d.appendChild(dr);
        }
      }
    }
    return d;
  }

  function pop(text, x, y, sz) {
    const d = document.createElement("div");
    d.className = "pop"; d.textContent = text; d.style.fontSize = `${sz}px`;
    d.style.left = `${x}px`; d.style.top = `${y}px`;
    box.appendChild(d);
    d.animate([{ transform: "translate(-50%,-50%) scale(.4)", opacity: 1 },
               { transform: "translate(-50%,-80%) scale(1.2)", opacity: 0 }], { duration: 900, fill: "forwards" })
      .onfinish = () => d.remove();
  }

  function startOf(f) {
    if (Array.isArray(f.start)) {
      const sz = num(f.start[2], 240) * u();
      return { x: f.start[0] * W(), y: f.start[1] * H() - sz * 0.62 };
    }
    return { x: W() * (0.2 + Math.random() * 0.6), y: H() + 60 * u() };
  }

  function hit(f) {
    const it = (st.items || {})[f.item];
    if (!it || !Array.isArray(f.cam)) return;
    const [cx, cy, cw, ch] = [f.cam[0] * W(), f.cam[1] * H(), f.cam[2] * W(), f.cam[3] * H()];
    const s0 = startOf(f);
    const end = { x: cx + cw * (0.2 + Math.random() * 0.6), y: cy + ch * (0.2 + Math.random() * 0.55) };
    const sz = 70 * u();
    const el = look(f.item, sz, "it");
    box.appendChild(el);
    const dist = Math.hypot(end.x - s0.x, end.y - s0.y);
    const glide = it.path === "glide";
    const arc = glide ? dist * 0.12 + 40 * u() : dist * 0.3 + H() * 0.1;
    const emojiPlane = glide && !it.pic;
    const frames = [], N = 18;
    let prev = s0, rot = 0;
    for (let i = 0; i <= N; i++) {
      const k = i / N;
      const x = s0.x + (end.x - s0.x) * k;
      let y = s0.y + (end.y - s0.y) * k - arc * 4 * k * (1 - k);
      if (glide) y += Math.sin(k * Math.PI * 3) * 12 * u();
      rot = glide ? Math.atan2(y - prev.y, x - prev.x) * 180 / Math.PI + (emojiPlane ? 45 : 0) : k * 540;
      if (i === 0 && glide) rot = Math.atan2(end.y - s0.y - arc, end.x - s0.x) * 180 / Math.PI + (emojiPlane ? 45 : 0);
      frames.push({ transform: `translate(${x - sz / 2}px, ${y - sz / 2}px) rotate(${rot.toFixed(1)}deg)` });
      prev = { x, y };
    }
    el.animate(frames, { duration: num(st.flight_ms, 900), easing: "linear", fill: "forwards" }).onfinish = () => {
      if (it.cam === "splat") {
        el.remove();
        const clip = document.createElement("div");
        clip.className = "clip";
        Object.assign(clip.style, { left: `${cx}px`, top: `${cy}px`, width: `${cw}px`, height: `${ch}px` });
        box.appendChild(clip);
        const big = Math.min(cw, ch) * 0.42;
        const lx = end.x - cx, ly = end.y - cy;
        const s = look(f.item, big, "mess");
        clip.appendChild(s);
        const tilt = (Math.random() - 0.5) * 30;
        const keep = num(st.splat_seconds, 8) * 1000;
        const at = (dy, sc, o, off) => ({ transform: `translate(${lx - big / 2}px, ${ly - big / 2 + dy}px) rotate(${tilt}deg) scale(${sc})`, opacity: o, offset: off });
        s.animate([at(0, 0.4, 1, 0), at(0, 1.15, 1, 0.03), at(0, 1, 1, 0.08), at(big * 0.12, 1, 1, 0.35),
                   at(big * 0.6, 1, 1, 0.8), at(big * 0.75, 1, 0, 1)], { duration: keep, fill: "forwards" })
          .onfinish = () => clip.remove();
      } else {
        if (it.cam === "bonk") pop("💫", end.x, end.y - sz * 0.5, sz * 0.8);
        const back = Math.sign(s0.x - end.x) || 1;
        const tr = (x, y, r) => `translate(${x - sz / 2}px, ${y - sz / 2}px) rotate(${r}deg)`;
        el.animate([{ transform: tr(end.x, end.y, rot) },
                    { transform: tr(end.x + back * sz * (it.cam === "bonk" ? 0.8 : 0.2), end.y - sz * (it.cam === "bonk" ? 0.6 : 0.1), rot + back * 40), offset: 0.2 },
                    { transform: tr(end.x + back * sz * 1.4, H() + sz, rot + back * 200) }], { duration: 1100, easing: "ease-in", fill: "forwards" })
          .onfinish = () => el.remove();
      }
    };
  }

  let outline = null;
  function showOutline(cam) {
    if (q.get("outline") === null) return;
    if (!outline) { outline = document.createElement("div"); outline.className = "outline"; box.appendChild(outline); }
    outline.style.display = Array.isArray(cam) ? "block" : "none";
    if (Array.isArray(cam)) Object.assign(outline.style, { left: `${cam[0] * 100}%`, top: `${cam[1] * 100}%`,
                                                           width: `${cam[2] * 100}%`, height: `${cam[3] * 100}%` });
  }

  function onState(s) {
    if (s.venue_cfg) st = { ...st, ...s.venue_cfg };
    if ("cam_rect" in s) showOutline(s.cam_rect);
    if (!s.fx) return;
    for (const f of s.fx) {
      if (!f.t || f.t <= lastT) continue;
      lastT = f.t;
      if (Array.isArray(f.cam)) showOutline(f.cam);
      if (f.t < OPENED || f.kind !== "throw" || f.to !== "cam" || st.cam_throws === false) continue;
      hit(f);
    }
  }

  if (q.get("mock") !== null) {
    st = { flight_ms: 900, splat_seconds: 8, items: {
      plane: { emoji: "✈️", path: "glide", cam: "bonk" }, spitwad: { emoji: "", path: "lob", cam: "splat", blob: "#e9e6dc" },
      rose: { emoji: "🌹", path: "lob", cam: "drop" }, tomato: { emoji: "🍅", path: "lob", cam: "splat", blob: "#d8322a" } } };
    const keys = Object.keys(st.items);
    const cam = [0.62, 0.08, 0.34, 0.34];
    const frame = document.createElement("div");
    frame.className = "mockcam";
    Object.assign(frame.style, { left: `${cam[0] * 100}%`, top: `${cam[1] * 100}%`, width: `${cam[2] * 100}%`, height: `${cam[3] * 100}%` });
    box.appendChild(frame);
    let i = 0;
    setInterval(() => onState({ fx: [{ t: Date.now() / 1000, kind: "throw", to: "cam", item: keys[i++ % keys.length],
                                       cam, start: [0.1 + Math.random() * 0.4, 0.85, 240] }] }), 2000);
    return;
  }
  const es = new EventSource("/events");
  es.addEventListener("state", (e) => { try { onState(JSON.parse(e.data)); } catch (_) {} });
})();
