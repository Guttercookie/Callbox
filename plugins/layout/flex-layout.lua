--[[
  Flex Layout for OBS  v0.4.0

  Adds two filters:
    Layout Region  - put on a SCENE. Sets the area its elements share
                     (margins, gap, lane sizes, animation speed).
    Layout Element - put on any SOURCE in that scene. Sets how it claims
                     space (priority, preferred position, sizing mode...).

  Show/hide an element and everything else slides/resizes to use the space.
  Managed items have their transform (position, bounds, rotation) controlled
  by this script, and their crop too when using Fill mode.
]]

obs = obslua

local VERSION = "0.4.0"

local regions  = {}   -- [filter data] = true
local elements = {}   -- [filter data] = true
local states   = {}   -- [scene#itemid] = animation state
local editing  = {}   -- [scene#itemid] = true while trim is being set by eye
local visState = {}   -- [scene#itemid] = "shown" | "hidden" | "exiting"
local exiting  = {}   -- [scene#itemid] = rect it is animating out to
local healT    = 0
local clock    = 0

---------------------------------------------------------------------------
-- Layout tables
---------------------------------------------------------------------------

local LANE = {
  center = "center",
  left = "left",   top_left = "left",   bottom_left = "left",
  right = "right", top_right = "right", bottom_right = "right",
  top = "top", bottom = "bottom",
}

-- order inside a side lane: 0 = packs to start, 1 = middle, 2 = packs to end
local VCLASS = {
  top_left = 0, top_right = 0,
  left = 1, right = 1, top = 1, bottom = 1, center = 1,
  bottom_left = 2, bottom_right = 2,
}

local ALIGN = {
  top_left = {0, 0},    top = {0.5, 0},    top_right = {1, 0},
  left = {0, 0.5},      center = {0.5, 0.5}, right = {1, 0.5},
  bottom_left = {0, 1}, bottom = {0.5, 1}, bottom_right = {1, 1},
}

local POSITIONS = {
  {"Center", "center"}, {"Left", "left"}, {"Right", "right"},
  {"Top", "top"}, {"Bottom", "bottom"},
  {"Top-left", "top_left"}, {"Top-right", "top_right"},
  {"Bottom-left", "bottom_left"}, {"Bottom-right", "bottom_right"},
}

local FIELDS = {"x", "y", "w", "h", "cl", "cr", "ct", "cb"}

-- Fill mode won't crop a source into a shape more than this many times
-- wider/taller than it really is (stops cams turning into slivers)
local MAX_CROP_SHAPE = 1.6

-- bounce: 0..1 from the region's "Bounce amount"
local EASE = {
  -- small overshoot past the target, then eases back
  back = function(p, b)
    local c1 = 0.6 + 2.4 * b
    local q = p - 1
    return 1 + (c1 + 1) * q * q * q + c1 * q * q
  end,
  -- damped spring: overshoots and wobbles a few times before settling
  spring = function(p, b)
    local k = math.pi * (1.5 + 3 * b)   -- how many wobbles
    local d = 7 - 3 * b                 -- how fast they die out
    local f = function(t) return 1 - math.exp(-d * t) * math.cos(k * t) end
    return f(p) / f(1)
  end,
  linear      = function(p) return p end,
  ease_out    = function(p) return 1 - (1 - p) ^ 3 end,
  ease_in_out = function(p)
    if p < 0.5 then return 4 * p * p * p end
    return 1 - ((-2 * p + 2) ^ 3) / 2
  end,
}

---------------------------------------------------------------------------
-- Layout math (pure - no OBS calls)
---------------------------------------------------------------------------

local function vclass(el) return VCLASS[el.cfg.position] or 1 end

local function align_of(cfg)
  local a = cfg.align
  if a == "auto" then a = cfg.position end
  local v = ALIGN[a] or ALIGN.center
  return v[1], v[2]
end

-- how much lane length an element wants at a given lane thickness
local function desired_len(el, thick, vertical, length)
  -- sized-to-slot browser sources take all the lane length they can get
  if el.cfg.match_browser and el.is_browser and length then return length end
  if el.cfg.mode == "fixed" then
    local w, h = el.natW * el.cfg.scale, el.natH * el.cfg.scale
    if vertical then
      if w > thick then h = h * thick / w end
      return h
    else
      if h > thick then w = w * thick / h end
      return w
    end
  end
  if vertical then return thick / el.aspect end
  return thick * el.aspect
end

-- turn a slot into the final drawn rect (+ crop for Fill)
local function place_inner(el, s)
  local r = {x = s.x, y = s.y, w = s.w, h = s.h}
  if s.w <= 0 or s.h <= 0 then r.w, r.h = 0, 0; return r end
  local mode = el.cfg.mode

  if mode == "stretch" then return r end

  if mode == "fill" then
    local sw, sh = el.rawW, el.rawH
    local cl, cr, ct, cb = 0, 0, 0, 0
    if sw > 0 and sh > 0 then
      -- never crop past MAX_CROP_SHAPE x the source's own shape; shrink instead
      local src = sw / sh
      local sa = math.max(src / MAX_CROP_SHAPE, math.min(src * MAX_CROP_SHAPE, s.w / s.h))
      if math.abs(sa - s.w / s.h) > 0.001 then
        local w, h
        if s.w / s.h > sa then h = s.h; w = h * sa else w = s.w; h = w / sa end
        local ax, ay = align_of(el.cfg)
        r.x, r.y = s.x + (s.w - w) * ax, s.y + (s.h - h) * ay
        r.w, r.h = w, h
      end
      if sw / sh > sa then
        local c = (sw - sh * sa) / 2; cl, cr = c, c
      else
        local c = (sh - sw / sa) / 2; ct, cb = c, c
      end
    end
    r.crop = true
    r.cl, r.cr, r.ct, r.cb = cl, cr, ct, cb
    return r
  end

  local w, h
  if mode == "fixed" then
    w, h = el.natW * el.cfg.scale, el.natH * el.cfg.scale
    local k = math.min(1, s.w / w, s.h / h)
    w, h = w * k, h * k
  else -- fit
    if s.w / s.h > el.aspect then h = s.h; w = h * el.aspect
    else w = s.w; h = w / el.aspect end
  end
  local ax, ay = align_of(el.cfg)
  r.x = s.x + (s.w - w) * ax
  r.y = s.y + (s.h - h) * ay
  r.w, r.h = w, h
  return r
end

-- every managed item gets its crop set: trim (empty edges) + any Fill crop
local function place(el, s)
  local r = place_inner(el, s)
  r.slot = {w = s.w, h = s.h}
  if not r.crop then r.crop = true; r.cl, r.cr, r.ct, r.cb = 0, 0, 0, 0 end
  r.cl, r.cr = r.cl + (el.tl or 0), r.cr + (el.tr or 0)
  r.ct, r.cb = r.ct + (el.tt or 0), r.cb + (el.tb or 0)
  return r
end

local function by_lane_order(a, b)
  local va, vb = vclass(a), vclass(b)
  if va ~= vb then return va < vb end
  if a.cfg.priority ~= b.cfg.priority then return a.cfg.priority < b.cfg.priority end
  return a.key < b.key
end

local function by_priority(a, b)
  if a.cfg.priority ~= b.cfg.priority then return a.cfg.priority < b.cfg.priority end
  return a.key < b.key
end

-- side lanes (vertical) and top/bottom strips (horizontal)
local function pack_lane(list, lane, vertical, gap, out)
  local n = #list
  if n == 0 then return end
  table.sort(list, by_lane_order)

  local thick  = vertical and lane.w or lane.h
  local length = vertical and lane.h or lane.w
  local start  = vertical and lane.y or lane.x

  local d, total, wsum = {}, gap * (n - 1), 0
  for i, el in ipairs(list) do
    d[i] = desired_len(el, thick, vertical, length)
    total = total + d[i]
    wsum = wsum + d[i] * el.cfg.weight
  end

  local pos, len = {}, {}
  if total > length then
    -- not enough room: share by desired size x weight, stacked in order
    local avail = math.max(0, length - gap * (n - 1))
    local p = start
    for i, el in ipairs(list) do
      len[i] = (wsum > 0) and (avail * d[i] * el.cfg.weight / wsum) or (avail / n)
      pos[i] = p
      p = p + len[i] + gap
    end
  else
    -- room to spare: start group packs to the start, end group to the end,
    -- middle group is centered in what's left
    local p, i = start, 1
    while i <= n and vclass(list[i]) == 0 do
      len[i], pos[i] = d[i], p
      p = p + d[i] + gap
      i = i + 1
    end
    local q, j = start + length, n
    while j >= i and vclass(list[j]) == 2 do
      len[j] = d[j]
      q = q - d[j]
      pos[j] = q
      q = q - gap
      j = j - 1
    end
    local m = 0
    for k = i, j do m = m + d[k] end
    if j >= i then m = m + gap * (j - i) end
    local mp = p + math.max(0, (q - p - m) / 2)
    for k = i, j do
      len[k], pos[k] = d[k], mp
      mp = mp + d[k] + gap
    end
  end

  for i, el in ipairs(list) do
    local s
    if vertical then s = {x = lane.x, y = pos[i], w = thick, h = len[i]}
    else s = {x = pos[i], y = lane.y, w = len[i], h = thick} end
    out[el.key] = place(el, s)
  end
end

local function pack_center(list, area, gap, out)
  local n = #list
  if n == 0 then return end
  table.sort(list, by_priority)
  local wsum = 0
  for _, el in ipairs(list) do wsum = wsum + el.cfg.weight end
  local avail = math.max(0, area.w - gap * (n - 1))
  local x = area.x
  for _, el in ipairs(list) do
    local w = avail * el.cfg.weight / wsum
    out[el.key] = place(el, {x = x, y = area.y, w = w, h = area.h})
    x = x + w + gap
  end
end

-- biggest "overlap neighbors" value in a lane, capped at the lane's size
local function lane_overlap(list, cap)
  local m = 0
  for _, el in ipairs(list) do m = math.max(m, el.cfg.overlap or 0) end
  return math.min(m, cap)
end

local function layout_pass(elems, collapsed, R, rs)
  local lanes = {left = {}, right = {}, top = {}, bottom = {}, center = {}}
  local floats = {}
  for _, el in ipairs(elems) do
    if not collapsed[el.key] then
      if el.cfg.float then table.insert(floats, el)
      else table.insert(lanes[LANE[el.cfg.position] or "center"], el) end
    end
  end

  local gap    = rs.gap
  local sideW  = R.w * rs.side_pct / 100
  local stripH = R.h * rs.strip_pct / 100
  local CW, CH = R.cw or (R.x + R.w), R.ch or (R.y + R.h)
  -- a lane with overlap reserves less space, so it draws over its neighbor
  local oL, oR = lane_overlap(lanes.left, sideW), lane_overlap(lanes.right, sideW)
  local oT, oB = lane_overlap(lanes.top, stripH), lane_overlap(lanes.bottom, stripH)

  -- how wide a top/bottom strip spans: between the side lanes (default),
  -- the whole region, or the whole canvas edge to edge. Widest element wins.
  local SPAN_RANK = {lane = 0, region = 1, canvas = 2}
  local function span_of(list)
    local best = "lane"
    for _, el in ipairs(list) do
      local s = el.cfg.span or "lane"
      if (SPAN_RANK[s] or 0) > SPAN_RANK[best] then best = s end
    end
    return best
  end
  local spanT, spanB = span_of(lanes.top), span_of(lanes.bottom)
  local hasT, hasB = #lanes.top > 0, #lanes.bottom > 0

  -- strip rows (y + height); canvas-span strips hug the canvas edge, not the margin
  local tY = (spanT == "canvas") and 0 or R.y
  local bY = (spanB == "canvas") and (CH - stripH) or (R.y + R.h - stripH)
  -- room left above/below once strips are placed
  local top_edge = R.y + (hasT and (math.max(0, tY + stripH - R.y) + gap - oT) or 0)
  local bot_edge = R.y + R.h - (hasB and (math.max(0, R.y + R.h - bY) + gap - oB) or 0)

  -- full-width strips run under/over the side lanes, so the side lanes get shorter
  local sY0 = (hasT and spanT ~= "lane") and top_edge or R.y
  local sY1 = (hasB and spanB ~= "lane") and bot_edge or (R.y + R.h)

  local cx0 = R.x + ((#lanes.left  > 0) and (sideW + gap - oL) or 0)
  local cx1 = R.x + R.w - ((#lanes.right > 0) and (sideW + gap - oR) or 0)
  local cy0, cy1 = top_edge, bot_edge

  local function strip_x(span)
    if span == "canvas" then return 0, CW end
    if span == "region" then return R.x, R.w end
    return cx0, cx1 - cx0
  end

  local out = {}
  pack_lane(lanes.left,   {x = R.x, y = sY0, w = sideW, h = sY1 - sY0}, true, gap, out)
  pack_lane(lanes.right,  {x = R.x + R.w - sideW, y = sY0, w = sideW, h = sY1 - sY0}, true, gap, out)
  local tx, tw = strip_x(spanT)
  local bx, bw = strip_x(spanB)
  pack_lane(lanes.top,    {x = tx, y = tY, w = tw, h = stripH}, false, gap, out)
  pack_lane(lanes.bottom, {x = bx, y = bY, w = bw, h = stripH}, false, gap, out)
  pack_center(lanes.center, {x = cx0, y = cy0, w = cx1 - cx0, h = cy1 - cy0}, gap, out)

  -- floating elements take no space; they sit over the region, or over the
  -- element they're attached to (and leave if that element isn't there)
  local byName = {}
  for _, list in pairs(lanes) do
    for _, el in ipairs(list) do byName[el.name or ""] = out[el.key] end
  end
  local gone = {}
  table.sort(floats, by_priority)
  for _, el in ipairs(floats) do
    local a = R
    if (el.cfg.attach or "") ~= "" then a = byName[el.cfg.attach] end
    local i = el.cfg.inset or 0
    if a and a.w > 0 and a.h > 0 and a.w - 2 * i > 0 and a.h - 2 * i > 0 then
      out[el.key] = place(el, {x = a.x + i, y = a.y + i, w = a.w - 2 * i, h = a.h - 2 * i})
    else
      gone[el.key] = true
    end
  end

  -- if a lane is too cramped, its lowest-priority collapsible element gives way
  for _, name in ipairs({"left", "right", "top", "bottom", "center"}) do
    local list, cramped = lanes[name], false
    for _, el in ipairs(list) do
      local r = out[el.key]
      if math.min(r.w, r.h) < el.cfg.min_size then cramped = true; break end
    end
    if cramped then
      local victim
      for _, el in ipairs(list) do
        if not el.cfg.keep then
          if not victim or el.cfg.priority > victim.cfg.priority
             or (el.cfg.priority == victim.cfg.priority and el.key > victim.key) then
            victim = el
          end
        end
      end
      if victim then return out, victim, gone end
    end
  end
  return out, nil, gone
end

local function compute(elems, R, rs)
  local collapsed = {}
  local out, victim, gone
  for _ = 1, #elems + 1 do
    out, victim, gone = layout_pass(elems, collapsed, R, rs)
    if not victim then break end
    collapsed[victim.key] = true
  end
  if victim then out, victim, gone = layout_pass(elems, collapsed, R, rs) end
  for k in pairs(gone) do collapsed[k] = true end
  return out, collapsed
end

---------------------------------------------------------------------------
-- Animation
---------------------------------------------------------------------------

local function copy(r)
  local c = {crop = r.crop or false}
  for _, f in ipairs(FIELDS) do c[f] = r[f] or 0 end
  return c
end

local function same(a, b)
  if (a.crop or false) ~= (b.crop or false) then return false end
  for _, f in ipairs(FIELDS) do
    if math.abs((a[f] or 0) - (b[f] or 0)) > 0.5 then return false end
  end
  return true
end

local function rnd(v) return math.floor(v + 0.5) end

local function apply(item, r, settle)
  local x, y, w, h = r.x, r.y, math.max(0, r.w), math.max(0, r.h)
  if settle then x, y, w, h = rnd(x), rnd(y), rnd(w), rnd(h) end

  obs.obs_sceneitem_defer_update_begin(item)
  if obs.obs_sceneitem_get_bounds_type(item) ~= obs.OBS_BOUNDS_STRETCH then
    obs.obs_sceneitem_set_bounds_type(item, obs.OBS_BOUNDS_STRETCH)
  end
  obs.obs_sceneitem_set_alignment(item, 5) -- top-left
  obs.obs_sceneitem_set_rot(item, 0)
  local p = obs.vec2(); p.x, p.y = x, y
  obs.obs_sceneitem_set_pos(item, p)
  local b = obs.vec2(); b.x, b.y = w, h
  obs.obs_sceneitem_set_bounds(item, b)
  if r.crop then
    local c = obs.obs_sceneitem_crop()
    c.left, c.right = rnd(math.max(0, r.cl)), rnd(math.max(0, r.cr))
    c.top, c.bottom = rnd(math.max(0, r.ct)), rnd(math.max(0, r.cb))
    obs.obs_sceneitem_set_crop(item, c)
  end
  obs.obs_sceneitem_defer_update_end(item)
end

local function drive(key, item, target, rs)
  local st = states[key]
  if not st then
    st = {cur = copy(target)}
    states[key] = st
    apply(item, st.cur, true)
    return
  end

  if not same(st.to or st.cur, target) then
    if rs.anim <= 0 then
      st.cur, st.to = copy(target), nil
      apply(item, st.cur, true)
      return
    end
    st.from, st.to, st.t0 = copy(st.cur), copy(target), clock
  end

  if st.to then
    local p = (clock - st.t0) / rs.anim
    if p >= 1 then
      st.cur, st.to = st.to, nil
      apply(item, st.cur, true)
    else
      local e = (EASE[rs.easing] or EASE.ease_in_out)(p, rs.bounce or 0.5)
      local c = {crop = st.to.crop}
      for _, f in ipairs(FIELDS) do c[f] = st.from[f] + (st.to[f] - st.from[f]) * e end
      st.cur = c
      apply(item, c, false)
    end
  end
end

---------------------------------------------------------------------------
-- Spring physics
---------------------------------------------------------------------------

local function zero()
  local v = {}
  for _, f in ipairs(FIELDS) do v[f] = 0 end
  return v
end

-- tension/bounciness are 0..1. Returns spring stiffness and damping.
local function spring_params(cfg, rs)
  local t, b = rs.tension, rs.springiness
  if cfg.spring_custom then t, b = cfg.tension, cfg.springiness end
  local w = 6 + 24 * t          -- natural frequency (rad/s)
  local z = 1 - 0.85 * b        -- damping ratio: 1 = no wobble, 0.15 = jelly
  return w * w, 2 * z * w
end

local function overlaps(ax, ay, aw, ah, bx, by, bw, bh)
  return math.min(ax + aw, bx + bw) - math.max(ax, bx) > 0
     and math.min(ay + ah, by + bh) - math.max(ay, by) > 0
end

local RESTITUTION = 0.3

-- push overlapping solid elements apart (only while something is moving)
local function collide(list)
  for i = 1, #list do
    local a = list[i]
    if a.solid then
      for j = i + 1, #list do
        local b = list[j]
        if b.solid and not (a.st.resting and b.st.resting) then
          local A, B, ao, bo = a.st.cur, b.st.cur, a.pad, b.pad
          local TA, TB = a.st.target, b.st.target
          -- pairs whose resting spots overlap on purpose never collide
          if not overlaps(TA.x + ao, TA.y + ao, TA.w - 2 * ao, TA.h - 2 * ao,
                          TB.x + bo, TB.y + bo, TB.w - 2 * bo, TB.h - 2 * bo) then
            local ax, ay, aw, ah = A.x + ao, A.y + ao, A.w - 2 * ao, A.h - 2 * ao
            local bx, by, bw, bh = B.x + bo, B.y + bo, B.w - 2 * bo, B.h - 2 * bo
            if aw > 0 and ah > 0 and bw > 0 and bh > 0 then
              local ox = math.min(ax + aw, bx + bw) - math.max(ax, bx)
              local oy = math.min(ay + ah, by + bh) - math.max(ay, by)
              if ox > 0 and oy > 0 then
                local ma, mb = a.mass, b.mass
                local f = (ox < oy) and "x" or "y"
                local pen = (f == "x") and ox or oy
                local ca = (f == "x") and (ax + aw / 2) or (ay + ah / 2)
                local cb = (f == "x") and (bx + bw / 2) or (by + bh / 2)
                local n = (ca <= cb) and 1 or -1  -- direction from a to b
                A[f] = A[f] - n * pen * mb / (ma + mb)
                B[f] = B[f] + n * pen * ma / (ma + mb)
                local vr = (b.st.vel[f] - a.st.vel[f]) * n
                if vr < 0 then
                  local jimp = -(1 + RESTITUTION) * vr / (1 / ma + 1 / mb)
                  a.st.vel[f] = a.st.vel[f] - jimp / ma * n
                  b.st.vel[f] = b.st.vel[f] + jimp / mb * n
                end
                a.st.resting, b.st.resting = false, false
              end
            end
          end
        end
      end
    end
  end
end

-- list entries: {st, item, cfg, solid, mass, pad}
local function physics(list, rs, dt)
  dt = math.min(dt, 0.05)
  local n = math.max(1, math.ceil(dt * 240))
  local h = dt / n
  for _, e in ipairs(list) do
    local st = e.st
    st.vel = st.vel or zero()
    st.cur.crop = st.target.crop
    e.k, e.c = spring_params(e.cfg, rs)
    if not same(st.cur, st.target) then st.resting = false end
  end
  for _ = 1, n do
    for _, e in ipairs(list) do
      local st = e.st
      if not st.resting then
        for _, f in ipairs(FIELDS) do
          local x, v = st.cur[f], st.vel[f]
          v = v + (e.k * (st.target[f] - x) - e.c * v) * h
          st.cur[f], st.vel[f] = x + v * h, v
        end
      end
    end
    if rs.collide then collide(list) end
  end
  for _, e in ipairs(list) do
    local st = e.st
    if not st.resting then
      local still = true
      for _, f in ipairs(FIELDS) do
        if math.abs(st.cur[f] - st.target[f]) > 0.5 or math.abs(st.vel[f]) > 2 then
          still = false; break
        end
      end
      if still then
        st.cur, st.vel, st.resting = copy(st.target), zero(), true
        apply(e.item, st.cur, true)
      else
        apply(e.item, st.cur, false)
      end
    end
  end
end

---------------------------------------------------------------------------
-- Reading scenes
---------------------------------------------------------------------------

local function item_info(item, cfg, key, name)
  local src = obs.obs_sceneitem_get_source(item)
  local rawW, rawH = obs.obs_source_get_width(src), obs.obs_source_get_height(src)
  -- trim = empty/transparent edges the source has (masks, frames); the
  -- layout treats the trimmed area as the source's real shape
  local tl, tr, tt, tb = cfg.trim_l, cfg.trim_r, cfg.trim_t, cfg.trim_b
  local w, h = rawW - tl - tr, rawH - tt - tb
  if w <= 0 or h <= 0 then w, h, tl, tr, tt, tb = rawW, rawH, 0, 0, 0, 0 end
  return {key = key, name = name, cfg = cfg, rawW = w, rawH = h, natW = w, natH = h,
          aspect = w / h, tl = tl, tr = tr, tt = tt, tb = tb,
          is_browser = obs.obs_source_get_unversioned_id(src) == "browser_source"}
end

-- where an element comes from / goes to when shown or hidden
local function enter_exit_rect(cfg, r, cw, ch)
  local c = copy(r)
  local style = cfg.anim_style
  if style == "auto" then
    -- edge/corner elements slide off their side; centered + floating ones grow
    style = (not cfg.float and (LANE[cfg.position] or "center") ~= "center") and "slide" or "grow"
  end
  if style == "slide" then
    local lane = LANE[cfg.position] or "center"
    if lane == "right" then c.x = cw + 20; return c end
    if lane == "left" then c.x = -r.w - 20; return c end
    if lane == "top" then c.y = -r.h - 20; return c end
    if lane == "bottom" then c.y = ch + 20; return c end
  end
  -- grow/shrink from its own center (also used for centered slide)
  c.x, c.y, c.w, c.h = r.x + r.w / 2, r.y + r.h / 2, 0, 0
  return c
end

-- true if something else (a Move filter, a manual drag...) changed the item
local function drifted(item, r)
  if obs.obs_sceneitem_get_bounds_type(item) ~= obs.OBS_BOUNDS_STRETCH then return true end
  local p, b = obs.vec2(), obs.vec2()
  obs.obs_sceneitem_get_pos(item, p)
  obs.obs_sceneitem_get_bounds(item, b)
  if math.abs(p.x - rnd(r.x)) > 1 or math.abs(p.y - rnd(r.y)) > 1 then return true end
  if math.abs(b.x - rnd(math.max(0, r.w))) > 1 or math.abs(b.y - rnd(math.max(0, r.h))) > 1 then return true end
  if r.crop then
    local c = obs.obs_sceneitem_crop()
    obs.obs_sceneitem_get_crop(item, c)
    if c.left ~= rnd(r.cl) or c.right ~= rnd(r.cr) or c.top ~= rnd(r.ct) or c.bottom ~= rnd(r.cb) then
      return true
    end
  end
  return false
end

local function begin_trim_edit(item, src, cfg)
  -- bounds off + plain scale, so Alt+drag crops normally;
  -- show only the saved trim, same size/spot as it was on screen
  local sw, sh = obs.obs_source_get_width(src), obs.obs_source_get_height(src)
  local cw = math.max(1, sw - cfg.trim_l - cfg.trim_r)
  local ch = math.max(1, sh - cfg.trim_t - cfg.trim_b)
  local b, p = obs.vec2(), obs.vec2()
  obs.obs_sceneitem_get_bounds(item, b)
  obs.obs_sceneitem_get_pos(item, p)
  local k = 1
  if b.x > 0 and b.y > 0 then k = math.min(b.x / cw, b.y / ch) end
  obs.obs_sceneitem_defer_update_begin(item)
  obs.obs_sceneitem_set_bounds_type(item, obs.OBS_BOUNDS_NONE)
  obs.obs_sceneitem_set_alignment(item, 5)
  local c = obs.obs_sceneitem_crop()
  c.left, c.right, c.top, c.bottom = cfg.trim_l, cfg.trim_r, cfg.trim_t, cfg.trim_b
  obs.obs_sceneitem_set_crop(item, c)
  local sc = obs.vec2(); sc.x, sc.y = k, k
  obs.obs_sceneitem_set_scale(item, sc)
  local np = obs.vec2()
  np.x, np.y = p.x + (b.x - cw * k) / 2, p.y + (b.y - ch * k) / 2
  obs.obs_sceneitem_set_pos(item, np)
  obs.obs_sceneitem_defer_update_end(item)
end

-- "Resize browser source to its slot": the page renders at the slot's real
-- size instead of being scaled, so a strip can fill a lane of any shape.
-- Only touched when the slot size changes, never per animation frame.
local browserSize = {}   -- [scene#itemid] = "WxH" last applied
local function match_browsers(byKey, cfgOf, targets, collapsed)
  for key, t in pairs(targets) do
    local cfg, item = cfgOf[key], byKey[key]
    if cfg and cfg.match_browser and item and t.slot and not collapsed[key] and not exiting[key] then
      local w, h = rnd(t.slot.w + cfg.trim_l + cfg.trim_r), rnd(t.slot.h + cfg.trim_t + cfg.trim_b)
      local tag = w .. "x" .. h
      if w >= 16 and h >= 16 and browserSize[key] ~= tag then
        local src = obs.obs_sceneitem_get_source(item)
        if src and obs.obs_source_get_unversioned_id(src) == "browser_source" then
          local s = obs.obs_source_get_settings(src)
          if obs.obs_data_get_int(s, "width") ~= w or obs.obs_data_get_int(s, "height") ~= h then
            obs.obs_data_set_int(s, "width", w)
            obs.obs_data_set_int(s, "height", h)
            obs.obs_source_update(src, s)
          end
          obs.obs_data_release(s)
          browserSize[key] = tag
        end
      end
    end
  end
end

local function run_scene(scene, sname, rs, byName, cw, ch, heal, dt)
  local items = obs.obs_scene_enum_items(scene)
  if not items then return end

  local elems, byKey, cfgOf, entering = {}, {}, {}, {}
  local spring = rs.motion == "spring"
  local animated_rs = spring or rs.anim > 0
  for _, item in ipairs(items) do
    local src = obs.obs_sceneitem_get_source(item)
    local name = src and obs.obs_source_get_name(src)
    local d = name and byName[name]
    if d then
      local cfg = d.cfg
      local key = sname .. "#" .. tostring(obs.obs_sceneitem_get_id(item))
      byKey[key], cfgOf[key] = item, cfg

      if cfg.edit then
        if not editing[key] then
          editing[key] = true
          begin_trim_edit(item, src, cfg)
        end
        local c = obs.obs_sceneitem_crop()
        obs.obs_sceneitem_get_crop(item, c)
        d.edit_crop = {l = c.left, r = c.right, t = c.top, b = c.bottom}
      elseif editing[key] then
        editing[key] = nil
        states[key] = nil -- snap back under layout control
      end

      local v = obs.obs_sceneitem_visible(item)
      local vs = visState[key]
      local animated = animated_rs and cfg.anim_style ~= "none"
      local sized = obs.obs_source_get_width(src) > 0 and obs.obs_source_get_height(src) > 0

      if vs == "exiting" then
        -- we keep it visible while it animates out; if it got hidden for
        -- real in the meantime, just finish
        if not v then visState[key], exiting[key] = "hidden", nil end
      elseif v then
        if vs == "hidden" and animated then entering[key] = true end
        visState[key] = "shown"
        if sized then table.insert(elems, item_info(item, cfg, key, name)) end
      else
        local st = states[key]
        if vs == "shown" and animated and st and not editing[key] then
          -- hidden: put it back on screen and play the exit first
          obs.obs_sceneitem_set_visible(item, true)
          visState[key] = "exiting"
          exiting[key] = enter_exit_rect(cfg, st.to or st.cur, cw, ch)
        else
          visState[key] = "hidden"
        end
      end
    end
  end

  local R = {x = rs.ml, y = rs.mt, w = cw - rs.ml - rs.mr, h = ch - rs.mt - rs.mb, cw = cw, ch = ch}
  local targets, collapsed = compute(elems, R, rs)
  match_browsers(byKey, cfgOf, targets, collapsed)

  -- collapsed elements shrink into their own center
  for key in pairs(collapsed) do
    local st = states[key]
    if st then
      local c = copy(st.to or st.cur)
      c.x, c.y, c.w, c.h = c.x + c.w / 2, c.y + c.h / 2, 0, 0
      targets[key] = c
    else
      targets[key] = nil
    end
  end

  for key, r in pairs(exiting) do
    if byKey[key] then targets[key] = r end
  end

  -- newly shown elements start from their entrance pose
  for key in pairs(entering) do
    local t = targets[key]
    if t and not collapsed[key] then
      local from = enter_exit_rect(cfgOf[key], t, cw, ch)
      if spring then
        states[key] = {cur = copy(from), vel = zero(), target = copy(t), resting = false}
      else
        states[key] = {cur = copy(from), from = copy(from), to = copy(t), t0 = clock}
      end
    end
  end

  local function at_rest(st)
    if spring then return st.resting end
    return not st.to
  end

  if spring then
    local list = {}
    for key, t in pairs(targets) do
      local item = byKey[key]
      if item and not editing[key] then
        local st = states[key]
        if not st then
          st = {cur = copy(t), vel = zero(), resting = true}
          states[key] = st
          apply(item, st.cur, true)
        end
        st.target = copy(t)
        st.to, st.from = nil, nil
        local cfg = cfgOf[key]
        table.insert(list, {
          st = st, item = item, cfg = cfg,
          solid = not cfg.float and not collapsed[key] and not exiting[key],
          mass = math.max(1, t.w * t.h) * (cfg.keep and 3 or 1),
          pad = (cfg.overlap or 0) + 2,
        })
      end
    end
    physics(list, rs, dt)
  else
    for key, t in pairs(targets) do
      local item = byKey[key]
      if item and not editing[key] then drive(key, item, t, rs) end
    end
  end

  if heal then
    for key in pairs(targets) do
      local item, st = byKey[key], states[key]
      if item and st and not editing[key] and at_rest(st) and drifted(item, st.cur) then
        apply(item, st.cur, true) -- put it back where the layout says
      end
    end
  end

  -- exits that finished (settled, fully offscreen, or shrunk away): hide for real
  local function gone_from_view(r)
    return r.w < 2 or r.h < 2 or r.x >= cw or r.y >= ch or r.x + r.w <= 0 or r.y + r.h <= 0
  end
  for key in pairs(exiting) do
    local st, item = states[key], byKey[key]
    if item and st and (at_rest(st) or gone_from_view(st.cur)) then
      obs.obs_sceneitem_set_visible(item, false)
      visState[key], exiting[key] = "hidden", nil
    end
  end

  obs.sceneitem_list_release(items)
end

-- These filters are only settings holders. They are kept DISABLED in OBS on
-- purpose: OBS then never calls into the script while rendering or measuring
-- sources (which can deadlock against the layout update and freeze OBS).
-- The "Active" checkbox is the real on/off switch.
local function keep_disabled(d)
  if d.source and obs.obs_source_enabled(d.source) then
    obs.obs_source_set_enabled(d.source, false)
  end
end

function script_tick(dt)
  clock = clock + dt
  healT = healT + dt
  local heal = healT >= 0.25
  if heal then healT = 0 end
  if next(regions) == nil then
    for d in pairs(elements) do keep_disabled(d) end
    return
  end

  local byName = {}
  for d in pairs(elements) do
    keep_disabled(d)
    if d.source and d.cfg.active then
      local parent = obs.obs_filter_get_parent(d.source)
      if parent then byName[obs.obs_source_get_name(parent)] = d end
    end
  end

  local ovi = obs.obs_video_info()
  obs.obs_get_video_info(ovi)

  for d in pairs(regions) do
    keep_disabled(d)
    if d.source and d.cfg.active then
      local parent = obs.obs_filter_get_parent(d.source)
      local scene = parent and obs.obs_scene_from_source(parent)
      if scene then
        run_scene(scene, obs.obs_source_get_name(parent), d.cfg, byName,
                  ovi.base_width, ovi.base_height, heal, dt)
      end
    end
  end
end

---------------------------------------------------------------------------
-- Filters
---------------------------------------------------------------------------

local function pass_through(d, effect)
  obs.obs_source_skip_video_filter(d.source)
end

local function add_list(props, id, label, entries)
  local p = obs.obs_properties_add_list(props, id, label,
    obs.OBS_COMBO_TYPE_LIST, obs.OBS_COMBO_FORMAT_STRING)
  for _, e in ipairs(entries) do obs.obs_property_list_add_string(p, e[1], e[2]) end
  return p
end

-- Layout Element ----------------------------------------------------------

local function read_element(d, s)
  local was_editing = d.cfg and d.cfg.edit
  local now_editing = obs.obs_data_get_bool(s, "edit_trim")
  if was_editing and not now_editing and d.edit_crop then
    -- save the crop that was dragged by eye as the new trim
    obs.obs_data_set_int(s, "trim_l", d.edit_crop.l)
    obs.obs_data_set_int(s, "trim_r", d.edit_crop.r)
    obs.obs_data_set_int(s, "trim_t", d.edit_crop.t)
    obs.obs_data_set_int(s, "trim_b", d.edit_crop.b)
  end
  d.cfg = {
    active   = obs.obs_data_get_bool(s, "active"),
    edit     = now_editing,
    priority = obs.obs_data_get_int(s, "priority"),
    position = obs.obs_data_get_string(s, "position"),
    mode     = obs.obs_data_get_string(s, "mode"),
    weight   = math.max(0.05, obs.obs_data_get_double(s, "weight")),
    min_size = obs.obs_data_get_int(s, "min_size"),
    keep     = obs.obs_data_get_bool(s, "keep"),
    align    = obs.obs_data_get_string(s, "align"),
    scale    = math.max(1, obs.obs_data_get_int(s, "scale")) / 100,
    trim_l   = obs.obs_data_get_int(s, "trim_l"),
    trim_r   = obs.obs_data_get_int(s, "trim_r"),
    trim_t   = obs.obs_data_get_int(s, "trim_t"),
    trim_b   = obs.obs_data_get_int(s, "trim_b"),
    float    = obs.obs_data_get_string(s, "behavior") == "float",
    overlap  = obs.obs_data_get_int(s, "overlap"),
    attach   = obs.obs_data_get_string(s, "attach"),
    inset    = obs.obs_data_get_int(s, "inset"),
    anim_style = obs.obs_data_get_string(s, "anim_style"),
    spring_custom = obs.obs_data_get_bool(s, "spring_custom"),
    tension     = obs.obs_data_get_int(s, "tension") / 100,
    springiness = obs.obs_data_get_int(s, "springiness") / 100,
    span          = obs.obs_data_get_string(s, "span"),
    match_browser = obs.obs_data_get_bool(s, "match_browser"),
  }
end

obs.obs_register_source({
  id = "flex_layout_element",
  type = obs.OBS_SOURCE_TYPE_FILTER,
  output_flags = obs.OBS_SOURCE_VIDEO,
  get_name = function() return "Layout Element" end,
  create = function(settings, source)
    local d = {source = source}
    read_element(d, settings)
    elements[d] = true
    obs.obs_source_set_enabled(source, false)
    return d
  end,
  destroy = function(d) elements[d] = nil; d.source = nil end,
  update = function(d, settings) read_element(d, settings) end,
  get_defaults = function(s)
    obs.obs_data_set_default_bool(s, "active", true)
    obs.obs_data_set_default_int(s, "priority", 2)
    obs.obs_data_set_default_string(s, "position", "center")
    obs.obs_data_set_default_string(s, "mode", "fit")
    obs.obs_data_set_default_double(s, "weight", 1.0)
    obs.obs_data_set_default_int(s, "min_size", 140)
    obs.obs_data_set_default_bool(s, "keep", false)
    obs.obs_data_set_default_string(s, "align", "auto")
    obs.obs_data_set_default_int(s, "scale", 100)
    obs.obs_data_set_default_bool(s, "edit_trim", false)
    obs.obs_data_set_default_string(s, "behavior", "space")
    obs.obs_data_set_default_int(s, "overlap", 0)
    obs.obs_data_set_default_string(s, "attach", "")
    obs.obs_data_set_default_int(s, "inset", 0)
    obs.obs_data_set_default_string(s, "anim_style", "auto")
    obs.obs_data_set_default_bool(s, "spring_custom", false)
    obs.obs_data_set_default_int(s, "tension", 45)
    obs.obs_data_set_default_int(s, "springiness", 40)
    obs.obs_data_set_default_string(s, "span", "lane")
    obs.obs_data_set_default_bool(s, "match_browser", false)
    for _, k in ipairs({"trim_l", "trim_r", "trim_t", "trim_b"}) do
      obs.obs_data_set_default_int(s, k, 0)
    end
  end,
  get_properties = function(d)
    local props = obs.obs_properties_create()
    obs.obs_properties_add_text(props, "eye_info",
      "This filter's eye icon stays off on purpose (keeps OBS from freezing). " ..
      "Use Active to turn it on/off.", obs.OBS_TEXT_INFO)
    obs.obs_properties_add_bool(props, "active", "Active")
    obs.obs_properties_add_int(props, "priority", "Priority (1 = highest)", 1, 99, 1)
    add_list(props, "position", "Preferred position", POSITIONS)
    add_list(props, "mode", "Sizing mode", {
      {"Fit (grow, keep shape)", "fit"},
      {"Fill (grow, crop edges)", "fill"},
      {"Fixed (keep own size, just slide)", "fixed"},
      {"Stretch (ignore shape)", "stretch"},
    })
    obs.obs_properties_add_float_slider(props, "weight", "Weight", 0.1, 5.0, 0.1)
    obs.obs_properties_add_int(props, "min_size", "Min size (px, shortest side)", 0, 4000, 1)
    obs.obs_properties_add_bool(props, "keep", "Never collapse")
    local a = {{"Auto (follow position)", "auto"}}
    for _, p in ipairs(POSITIONS) do table.insert(a, p) end
    add_list(props, "align", "Alignment in slot", a)
    obs.obs_properties_add_int_slider(props, "scale", "Fixed mode scale (%)", 5, 200, 1)
    add_list(props, "span", "Top/bottom strip width", {
      {"Between the side lanes", "lane"},
      {"Full region width (side lanes get shorter)", "region"},
      {"Edge to edge (whole canvas, ignores margins)", "canvas"},
    })
    obs.obs_properties_add_bool(props, "match_browser",
      "Browser source: resize the page to its slot (no scaling)")
    add_list(props, "anim_style", "Show/hide animation", {
      {"Auto (edges slide, center/floating grow)", "auto"},
      {"Grow / shrink", "grow"}, {"Slide in / out from its side", "slide"}, {"None", "none"},
    })
    obs.obs_properties_add_bool(props, "spring_custom", "Own spring feel (instead of the region's)")
    obs.obs_properties_add_int_slider(props, "tension", "Own spring: tension", 0, 100, 1)
    obs.obs_properties_add_int_slider(props, "springiness", "Own spring: bounciness", 0, 100, 1)
    add_list(props, "behavior", "Layout behavior", {
      {"Takes space (others make room)", "space"},
      {"Floats (sits on top, takes no space)", "float"},
    })
    obs.obs_properties_add_int(props, "overlap",
      "Overlap neighbors by (px) - space-taking only", 0, 4000, 1)
    local at = obs.obs_properties_add_list(props, "attach",
      "Float: attach to (blank = whole region)", obs.OBS_COMBO_TYPE_EDITABLE,
      obs.OBS_COMBO_FORMAT_STRING)
    obs.obs_property_list_add_string(at, "", "")
    local srcs = obs.obs_enum_sources()
    if srcs then
      for _, src in ipairs(srcs) do
        local n = obs.obs_source_get_name(src)
        obs.obs_property_list_add_string(at, n, n)
      end
      obs.source_list_release(srcs)
    end
    obs.obs_properties_add_int(props, "inset",
      "Float: inset from edges (px, negative = hang outside)", -2000, 2000, 1)
    obs.obs_properties_add_text(props, "trim_info",
      "Trim: cut off empty/transparent edges (e.g. around a masked or framed cam) " ..
      "so the layout uses the visible part's real shape.", obs.OBS_TEXT_INFO)
    obs.obs_properties_add_bool(props, "edit_trim", "Set trim by eye (pauses layout for this source)")
    obs.obs_properties_add_text(props, "edit_info",
      "Turn on, then Alt+drag the source's edges in the preview until they hug " ..
      "the visible pixels. Turn off to save it as the trim.", obs.OBS_TEXT_INFO)
    obs.obs_properties_add_int(props, "trim_l", "Trim left (px)", 0, 8000, 1)
    obs.obs_properties_add_int(props, "trim_r", "Trim right (px)", 0, 8000, 1)
    obs.obs_properties_add_int(props, "trim_t", "Trim top (px)", 0, 8000, 1)
    obs.obs_properties_add_int(props, "trim_b", "Trim bottom (px)", 0, 8000, 1)
    return props
  end,
  video_render = pass_through,
})

-- Layout Region -----------------------------------------------------------

local function read_region(d, s)
  d.cfg = {
    active = obs.obs_data_get_bool(s, "active"),
    ml = obs.obs_data_get_int(s, "margin_left"),
    mr = obs.obs_data_get_int(s, "margin_right"),
    mt = obs.obs_data_get_int(s, "margin_top"),
    mb = obs.obs_data_get_int(s, "margin_bottom"),
    gap = obs.obs_data_get_int(s, "gap"),
    side_pct  = obs.obs_data_get_double(s, "side_pct"),
    strip_pct = obs.obs_data_get_double(s, "strip_pct"),
    anim   = obs.obs_data_get_int(s, "anim_ms") / 1000,
    easing = obs.obs_data_get_string(s, "easing"),
    bounce = obs.obs_data_get_int(s, "bounce") / 100,
    motion = obs.obs_data_get_string(s, "motion"),
    tension = obs.obs_data_get_int(s, "tension") / 100,
    springiness = obs.obs_data_get_int(s, "springiness") / 100,
    collide = obs.obs_data_get_bool(s, "collide"),
  }
end

obs.obs_register_source({
  id = "flex_layout_region",
  type = obs.OBS_SOURCE_TYPE_FILTER,
  output_flags = obs.OBS_SOURCE_VIDEO,
  get_name = function() return "Layout Region" end,
  create = function(settings, source)
    local d = {source = source}
    read_region(d, settings)
    regions[d] = true
    obs.obs_source_set_enabled(source, false)
    return d
  end,
  destroy = function(d) regions[d] = nil; d.source = nil end,
  update = function(d, settings) read_region(d, settings) end,
  get_defaults = function(s)
    obs.obs_data_set_default_bool(s, "active", true)
    obs.obs_data_set_default_int(s, "margin_left", 40)
    obs.obs_data_set_default_int(s, "margin_right", 40)
    obs.obs_data_set_default_int(s, "margin_top", 40)
    obs.obs_data_set_default_int(s, "margin_bottom", 40)
    obs.obs_data_set_default_int(s, "gap", 24)
    obs.obs_data_set_default_double(s, "side_pct", 28)
    obs.obs_data_set_default_double(s, "strip_pct", 22)
    obs.obs_data_set_default_int(s, "anim_ms", 450)
    obs.obs_data_set_default_string(s, "easing", "ease_in_out")
    obs.obs_data_set_default_int(s, "bounce", 40)
    obs.obs_data_set_default_string(s, "motion", "spring")
    obs.obs_data_set_default_int(s, "tension", 45)
    obs.obs_data_set_default_int(s, "springiness", 40)
    obs.obs_data_set_default_bool(s, "collide", true)
  end,
  get_properties = function(d)
    local props = obs.obs_properties_create()
    obs.obs_properties_add_text(props, "eye_info",
      "This filter's eye icon stays off on purpose (keeps OBS from freezing). " ..
      "Use Active to turn it on/off.", obs.OBS_TEXT_INFO)
    obs.obs_properties_add_bool(props, "active", "Active")
    obs.obs_properties_add_int(props, "margin_left", "Margin left (px)", 0, 4000, 1)
    obs.obs_properties_add_int(props, "margin_right", "Margin right (px)", 0, 4000, 1)
    obs.obs_properties_add_int(props, "margin_top", "Margin top (px)", 0, 4000, 1)
    obs.obs_properties_add_int(props, "margin_bottom", "Margin bottom (px)", 0, 4000, 1)
    obs.obs_properties_add_int(props, "gap", "Gap between elements (px)", 0, 500, 1)
    obs.obs_properties_add_float_slider(props, "side_pct", "Side lane width (%)", 5, 50, 0.5)
    obs.obs_properties_add_float_slider(props, "strip_pct", "Top/bottom strip height (%)", 5, 50, 0.5)
    add_list(props, "motion", "Motion", {
      {"Springs (physics)", "spring"}, {"Curves (fixed length)", "curve"},
    })
    obs.obs_properties_add_int_slider(props, "tension", "Springs: tension (how hard it pulls)", 0, 100, 1)
    obs.obs_properties_add_int_slider(props, "springiness", "Springs: bounciness (how much it wobbles)", 0, 100, 1)
    obs.obs_properties_add_bool(props, "collide", "Springs: elements push each other while moving")
    obs.obs_properties_add_int(props, "anim_ms", "Curves: animation length (ms, 0 = instant)", 0, 5000, 10)
    add_list(props, "easing", "Curves: easing", {
      {"Spring (bouncy, wobbles)", "spring"}, {"Back (small overshoot)", "back"},
      {"Ease in-out", "ease_in_out"}, {"Ease out", "ease_out"}, {"Linear", "linear"},
    })
    obs.obs_properties_add_int_slider(props, "bounce", "Curves: bounce amount (Spring/Back)", 0, 100, 1)
    return props
  end,
  video_render = pass_through,
})

---------------------------------------------------------------------------

function script_description()
  return "<b>Flex Layout</b> v" .. VERSION .. "<br>" ..
    "Add <b>Layout Region</b> to a scene, then <b>Layout Element</b> to sources in it. " ..
    "Visible elements share the space and slide/resize when something is shown or hidden."
end

-- exposed for offline testing only
FLEX_TEST = {compute = compute}
