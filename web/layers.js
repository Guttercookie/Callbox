// Shared by the strip and venue pages: draws one person's picture as layers
// (glow, edge, art for resting + the same for talking) and applies their edge effects.
// The edge is baked by Callbox (shape, color, boil); the page only does what moves:
// rgb hue spin, glow pulsing, pulse on talk, sparkles, holo sheen.
(function () {
  "use strict";

  function img(cls) {
    const i = document.createElement("img");
    i.className = cls;
    i.alt = "";
    return i;
  }

  // host: the element that holds the pictures (cropped/zoomed); outer: outside the crop (sparkles)
  function make(host, outer) {
    const L = {
      glow: img("pic glow"), edge: img("pic edge"), art: img("pic art"),
      glowT: img("pic talk glow"), edgeT: img("pic talk edge"), artT: img("pic talk art"),
      holo: document.createElement("div"), sparks: document.createElement("div"),
      outer, host, urls: {}, fx: "", hasTalk: false,
    };
    L.holo.className = "holo";
    L.bake = document.createElement("div");
    L.bake.className = "bake";
    const bt = document.createElement("span");
    bt.textContent = "baking…";
    L.bake.appendChild(bt);
    L.sparks.className = "sparks";
    for (let i = 0; i < 4; i++) {
      const s = document.createElement("span");
      s.textContent = "✦";
      s.style.setProperty("--i", i);
      L.sparks.appendChild(s);
    }
    host.append(L.glow, L.edge, L.art, L.glowT, L.edgeT, L.artT, L.holo);
    outer.appendChild(L.bake);
    outer.appendChild(L.sparks);
    // everything that has to be sized/moved like the picture (zoom + focus)
    L.imgs = [L.glow, L.edge, L.art, L.glowT, L.edgeT, L.artT, L.holo];
    return L;
  }

  function put(L, key, el, url) {
    if (L.urls[key] === url) return;
    L.urls[key] = url;
    if (url) el.src = url; else el.removeAttribute("src");
    el.style.display = url ? "" : "none";
  }

  // m: the person from the page state. Returns the resting art url ("" while it's being baked).
  function set(L, m) {
    const layered = !!m.art;
    const rest = layered
      ? ((m.deafened && m.art_deaf) || (m.muted && m.art_mute) || m.art)
      : ((m.deafened && m.pic_deaf) || (m.muted && m.pic_mute) || m.pic || "");
    const talk = layered ? (m.art_talk || "") : (m.pic_talk || "");
    put(L, "art", L.art, rest);
    put(L, "artT", L.artT, talk);
    put(L, "edge", L.edge, layered ? m.edge : "");
    put(L, "edgeT", L.edgeT, layered && talk ? (m.edge_talk || m.edge) : "");
    const fx = (layered && m.fx) || {};
    const flair = fx.flair || [];
    const glowOn = fx.color === "glow" || flair.includes("pulse");
    put(L, "glow", L.glow, glowOn ? m.glow : "");
    put(L, "glowT", L.glowT, glowOn && talk ? (m.glow_talk || m.glow) : "");
    const cls = ["fx-" + (fx.color || "white")].concat(flair.map((f) => "fx-" + f)).join(" ");
    if (cls !== L.fx) {
      for (const c of L.fx.split(" ")) if (c) L.outer.classList.remove(c);
      for (const c of cls.split(" ")) if (c) L.outer.classList.add(c);
      L.fx = cls;
    }
    const holoMask = flair.includes("holo") && rest ? `url("${rest}")` : "";
    if (L.urls.holo !== holoMask) {
      L.urls.holo = holoMask;
      L.holo.style.webkitMaskImage = holoMask;
      L.holo.style.maskImage = holoMask;
    }
    L.sparks.style.setProperty("--c", fx.c1 || "#fff");
    L.hasTalk = !!talk;
    L.outer.classList.toggle("baking", !!m.baking);
    return rest;
  }

  // talking right now (pulse on talk listens to this; separate from the talking-picture swap)
  function speak(L, on) {
    if (L.speaking === on) return;
    L.speaking = on;
    L.outer.classList.toggle("speaking", on);
  }

  window.CBLayers = { make, set, speak };
})();
