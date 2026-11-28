// BrewPOS pitch stage. Everything on screen is a function of time t (seconds): window.__render(t).
// scripts/render_pitch_video.py calls __init(durations) with the measured length of each voiced beat, gets back the timeline
// (including which slice of the demo recording plays when, and how fast), then captures frame by frame. The recording itself
// is composited underneath by ffmpeg, in the FOOT rectangle, where this page is transparent.
(function () {
  const T = { lead: 0.9, firstLead: 1.4, gap: 0.42, tail: 0.8, xfade: 0.7, endHold: 1.8 };
  const FOOT = { x: 128, y: 150, w: 1664, h: 820 };      // where the 1920 x 946 recording plays (scale 0.8667)
  const SRC = { w: 1920, h: 946 };
  const SPEED = { min: 0.5, max: 2.5, prefer: 2.2, maxExtend: 3 };
  const ease = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : 1 - Math.pow(1 - x, 3));
  const easeIO = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  let TL = null, SCRIPT = null;
  const S = { arch: { key: null, t0: 0, from: null, to: null, slot: 0, slotT: -9 },
              demo: { key: null, t0: 0, from: null, to: null, beat: null, beatT: -9 } };

  // ---- timeline -------------------------------------------------------------------------------------------------------
  function build(script, durations) {
    let t = 0;
    const scenes = [], beats = {}, windows = [];
    script.scenes.forEach((sc, i) => {
      const start = t;
      t += i === 0 ? T.firstLead : T.lead;
      sc.beats.forEach((b, j) => {
        const dur = durations[b.id] ?? Math.max(1.6, b.text.split(/\s+/).length / 2.6);
        const last = j === sc.beats.length - 1;
        let extra = 0;
        if (b.demo) {  // give the footage room to play at a watchable speed: a short silent hold, at most a few seconds
          const need = (b.demo.to - b.demo.from) / SPEED.prefer, avail = dur + (last ? T.tail : T.gap);
          if (need > avail) extra = Math.min(SPEED.maxExtend, need - avail);
        }
        beats[b.id] = { start: t, dur, scene: sc.id, text: b.text, arch: b.arch || null, demo: b.demo || null };
        t += dur + extra + (b.pause_after || 0) + (last ? 0 : T.gap);
      });
      t += i === script.scenes.length - 1 ? T.endHold : T.tail;
      scenes.push({ id: sc.id, chapter: sc.chapter, start, end: t });
    });
    // footage windows: inside a demo scene, each beat owns the time from just before it starts to just before the next one
    for (const sc of scenes) {
      const ids = script.scenes.find((s) => s.id === sc.id).beats.filter((b) => b.demo).map((b) => b.id);
      ids.forEach((id, j) => {
        const b = beats[id];
        const ws = j === 0 ? sc.start : b.start - 0.2;
        const we = j === ids.length - 1 ? sc.end : beats[ids[j + 1]].start - 0.2;
        const len = b.demo.to - b.demo.from;
        const speed = clamp(len / (we - ws), SPEED.min, SPEED.max);
        const play = Math.min(len / speed, we - ws);
        windows.push({ beat: id, start: ws, end: we, from: b.demo.from, speed, srcEnd: b.demo.from + play * speed });
      });
    }
    return { total: t, scenes, beats, windows };
  }

  const windowAt = (t) => TL.windows.find((w) => t >= w.start && t < w.end) || null;
  const srcAt = (t) => { const w = windowAt(t); return w ? Math.min(w.srcEnd, w.from + (t - w.start) * w.speed) : null; };
  function cueAt(list, src) { let v = null; for (const [at, val] of list) { if (src >= at) v = val; } return v; }

  // ---- spotlight (shared by the diagram and the demo) ------------------------------------------------------------------
  function lerpRects(a, b, k) {
    return b.map((r, i) => { const f = a[Math.min(i, a.length - 1)] || r; return r.map((v, n) => f[n] + (v - f[n]) * k); });
  }
  function spotAt(st, t) {
    if (!st.to) return [];
    return lerpRects(st.from || st.to, st.to, easeIO((t - st.t0) / 0.7));
  }
  function retarget(st, key, rects, since, t) {
    if (key === st.key) return;
    st.from = st.to ? spotAt(st, since) : null;
    st.to = rects; st.t0 = since; st.key = key;
  }
  const roundRect = (x, y, w, h, r) =>
    `M${x + r},${y}H${x + w - r}A${r},${r} 0 0 1 ${x + w},${y + r}V${y + h - r}A${r},${r} 0 0 1 ${x + w - r},${y + h}H${x + r}A${r},${r} 0 0 1 ${x},${y + h - r}V${y + r}A${r},${r} 0 0 1 ${x + r},${y}Z`;

  // ---- architecture ---------------------------------------------------------------------------------------------------
  const ARCH = { w: 1280, h: 1030, full: [0, 0, 1280, 1030] };
  async function setupArch() {
    const svg = await (await fetch("../docs/media/architecture.svg")).text();
    $("#diagram").innerHTML = svg + `<svg id="archspot" viewBox="0 0 ${ARCH.w} ${ARCH.h}"></svg>`;
    const d = $("#diagram svg");
    d.removeAttribute("width"); d.removeAttribute("height");
    $$(".sync", d).forEach((el) => { el.style.animation = "none"; });
  }
  function panelHTML(a) {
    if (!a) return "";
    return `<div class="pn ${a.n ? "" : "none"}">${a.n}</div><div class="ptitle">${a.title}</div><div class="pbody">${a.body}</div>` +
      (a.decision ? `<div class="pdec"><b>Decision</b>${a.decision}</div>` : "") + (a.why ? `<div class="pwhy"><b>Why</b>${a.why}</div>` : "");
  }
  function renderArch(t) {
    const ids = Object.keys(TL.beats).filter((id) => TL.beats[id].arch);
    let cur = ids[0];
    for (const id of ids) if (TL.beats[id].start - 0.25 <= t) cur = id;
    const b = TL.beats[cur], since = Math.max(0, b.start - 0.25);
    const focus = b.arch.focus.length ? b.arch.focus : [ARCH.full];
    if (S.arch.key !== cur) {
      const before = S.arch.dimTo === undefined ? 0 : S.arch.dimFrom + (S.arch.dimTo - S.arch.dimFrom) * ease((since - S.arch.t0) / 0.6);
      S.arch.dimFrom = before; S.arch.dimTo = b.arch.focus.length ? 1 : 0;
    }
    retarget(S.arch, cur, focus, since, t);
    const dim = S.arch.dimFrom + (S.arch.dimTo - S.arch.dimFrom) * ease((t - since) / 0.6);
    const rects = spotAt(S.arch, t);
    const holes = rects.map(([x, y, w, h]) => roundRect(x - 8, y - 8, w + 16, h + 16, 16)).join("");
    $("#archspot").innerHTML =
      `<path d="M0,0H${ARCH.w}V${ARCH.h}H0Z${holes}" fill="rgba(8,19,15,${(0.58 * dim).toFixed(3)})" fill-rule="evenodd"/>` +
      rects.map(([x, y, w, h]) => `<path d="${roundRect(x - 8, y - 8, w + 16, h + 16, 16)}" fill="none" stroke="#1fbf83" stroke-width="4" opacity="${dim.toFixed(3)}"/>`).join("");
    // moving dashes on the replication lines
    $$("#diagram .sync").forEach((el) => { el.style.strokeDashoffset = (-t * 24).toFixed(2); });
    // the right-hand panel: cross-fade between two slots
    if (S.arch.panel !== cur) {
      S.arch.panel = cur; S.arch.slot = 1 - S.arch.slot; S.arch.slotT = since;
      $(S.arch.slot ? "#slotB" : "#slotA").innerHTML = panelHTML(b.arch);
    }
    const k = ease((t - S.arch.slotT) / 0.55);
    const inn = $(S.arch.slot ? "#slotB" : "#slotA"), out = $(S.arch.slot ? "#slotA" : "#slotB");
    inn.style.opacity = k; inn.style.transform = `translateY(${(1 - k) * 22}px)`;
    out.style.opacity = 1 - ease((t - S.arch.slotT) / 0.35); out.style.transform = "none";
  }

  // ---- demo overlay ---------------------------------------------------------------------------------------------------
  const toStage = ([x, y, w, h]) => { const k = FOOT.w / SRC.w; return [FOOT.x + x * k, FOOT.y + y * k, w * k, h * k]; };
  function renderDemo(t, op) {
    $("#demo").style.opacity = op;
    $("#footframe").style.opacity = op;
    $("#bgB").style.opacity = 1 - op;
    if (op <= 0.001) return;
    const w = windowAt(t) || TL.windows.reduce((a, x) => (x.start <= t ? x : a), TL.windows[0]);
    const b = TL.beats[w.beat];
    const d = b.demo;
    if (S.demo.beat !== w.beat) {
      S.demo.beat = w.beat; S.demo.beatT = w.start;
      $("#actlabel").textContent = d.label;
      $("#dcap").innerHTML = d.cap.replace(/(SELECT .*)$/, "<code>$1</code>");
    }
    const lk = ease((t - S.demo.beatT) / 0.5);
    $("#actlabel").style.opacity = lk; $("#actlabel").style.transform = `translateX(${(1 - lk) * -14}px)`;
    $("#dcap").style.opacity = 0.2 + 0.8 * lk;

    // spotlight: the most recent group of panes (entries that share the latest reveal time)
    const at = (f) => (f[1] === 0 ? w.start : b.start + f[1] * b.dur);
    const shown = d.focus.filter((f) => at(f) <= t);
    const tLast = shown.length ? Math.max(...shown.map(at)) : w.start;
    const group = shown.filter((f) => at(f) === tLast);
    const key = w.beat + "|" + group.map((f) => f[0]).join(",");
    retarget(S.demo, key, group.map((f) => SCRIPT.panes[f[0]]), tLast, t);
    const rects = spotAt(S.demo, t).map(toStage);
    const tagK = ease((t - tLast) / 0.45);
    const holes = rects.map(([x, y, ww, h]) => roundRect(x + 2, y + 2, ww - 4, h - 4, 10)).join("");
    $("#spot").innerHTML = rects.length
      ? `<path d="${roundRect(FOOT.x, FOOT.y, FOOT.w, FOOT.h, 14)}${holes}" fill="rgba(5,12,9,.6)" fill-rule="evenodd"/>` +
        rects.map(([x, y, ww, h]) => `<path d="${roundRect(x + 2, y + 2, ww - 4, h - 4, 10)}" fill="none" stroke="#1fbf83" stroke-width="4"/>`).join("")
      : "";
    $("#tags").innerHTML = rects.map(([x, y, ww], i) =>
      `<div class="tagpill" style="right:${(1920 - x - ww + 14).toFixed(1)}px;top:${(y + 12).toFixed(1)}px;opacity:${tagK.toFixed(3)}">${group[i] ? group[i][2] : ""}</div>`).join("");

    // status pills follow the recording's own clock
    const src = srcAt(t) ?? w.srcEnd;
    const link = cueAt(SCRIPT.cues.link, src) || "online";
    const lp = $("#linkpill");
    lp.className = `pill ${link}`;
    $("#linktxt").textContent = link === "online" ? "ONLINE" : "OFFLINE";
    const n = cueAt(SCRIPT.cues.cloud, src);
    $("#cloudpill").style.display = n === null ? "none" : "flex";
    if (n !== null) $("#cloudnum").textContent = n;
    const sp = $("#speedpill");
    const live = t < w.start + (w.srcEnd - w.from) / w.speed;
    sp.style.display = live && Math.abs(w.speed - 1) > 0.15 ? "flex" : "none";
    sp.textContent = `▶ ${w.speed.toFixed(1)}× speed`;
  }

  // ---- scenes ---------------------------------------------------------------------------------------------------------
  function appearTime(el) {
    const b = TL.beats[el.dataset.at];
    return b ? b.start + parseFloat(el.dataset.frac || 0) * b.dur : Infinity;
  }
  function renderScene(sc, t) {
    const el = $(`.scene[data-scene="${sc.id}"]`);
    const half = T.xfade / 2;
    const fin = sc.start === 0 ? 1 : ease((t - sc.start + half) / T.xfade);
    const op = Math.min(fin, 1 - ease((t - sc.end + half) / T.xfade));
    el.style.opacity = op;
    el.style.visibility = op > 0.001 ? "visible" : "hidden";
    if (op <= 0.001) return 0;
    $$("[data-at]", el).forEach((n) => {
      let k = ease((t - appearTime(n)) / (n.classList.contains("pane") ? 0.6 : 0.75));
      if (n.dataset.out) {
        const o = TL.beats[n.dataset.out];
        if (o) k *= 1 - ease((t - (o.start + parseFloat(n.dataset.outFrac || 0) * o.dur)) / 0.5);
      }
      const fx = n.dataset.fx || (n.classList.contains("pane") ? "fade" : "rise");
      n.style.opacity = k;
      n.style.visibility = k > 0.001 ? "visible" : "hidden";
      if (fx === "rise") n.style.transform = `translateY(${(1 - k) * 28}px)`;
      if (fx === "pop") n.style.transform = `scale(${0.6 + 0.4 * k})`;
    });
    return op;
  }
  function chapters(t) {
    const names = [...new Set(TL.scenes.map((s) => s.chapter).filter(Boolean))];
    const cur = TL.scenes.find((s) => t >= s.start && t < s.end) || TL.scenes[TL.scenes.length - 1];
    const ci = names.indexOf(cur.chapter);
    $("#chapters").innerHTML = names.map((n, i) => `<span class="${i === ci ? "on" : i < ci ? "done" : ""}">${n}</span>`).join("");
  }

  function render(t) {
    let chrome = 0, demo = 0;
    for (const sc of TL.scenes) {
      const op = renderScene(sc, t);
      if (sc.chapter && sc.id !== "close") chrome = Math.max(chrome, op);
      if (sc.id.startsWith("demo")) demo = Math.max(demo, op);
      if (sc.id === "arch" && op > 0.001) renderArch(t);
    }
    // between two demo scenes the overlay stays up
    const inDemo = TL.scenes.some((s) => s.id.startsWith("demo") && t >= s.start && t < s.end);
    const first = TL.scenes.find((s) => s.id.startsWith("demo")), last = [...TL.scenes].reverse().find((s) => s.id.startsWith("demo"));
    if (inDemo && t > first.start + T.xfade && t < last.end - T.xfade) demo = 1;
    renderDemo(t, demo);
    $("#chrome").style.opacity = chrome;
    chapters(t);
    $("#bar").style.width = `${(100 * t / TL.total).toFixed(3)}%`;
    for (const g of $$(".g1")) g.style.transform = `translate(${Math.sin(t * 0.07) * 90}px, ${Math.cos(t * 0.05) * 60}px)`;
    for (const g of $$(".g2")) g.style.transform = `translate(${Math.cos(t * 0.06) * 80}px, ${Math.sin(t * 0.045) * 70}px)`;
    $("#fade").style.opacity = ease((t - (TL.total - 1.0)) / 1.0);
  }

  function setupFootage() {
    const { x, y, w, h } = FOOT, r = 14;
    const hole = roundRect(x, y, w, h, r);
    const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='1920' height='1080'><path fill-rule='evenodd' d='M0,0H1920V1080H0Z${hole}'/></svg>`;
    const url = `url("data:image/svg+xml;utf8,${encodeURIComponent(svg)}")`;
    const a = $("#bgA");
    a.style.webkitMaskImage = url; a.style.maskImage = url;
    $("#bgB").style.clipPath = `inset(${y - 3}px ${1920 - x - w - 3}px ${1080 - y - h - 3}px ${x - 3}px round ${r + 3}px)`;
    Object.assign($("#footframe").style, { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px` });
  }

  // ---- entry points ---------------------------------------------------------------------------------------------------
  window.__init = async (durations = {}) => {
    SCRIPT = await (await fetch("script.json")).json();
    TL = build(SCRIPT, durations);
    setupFootage();
    await setupArch();
    await document.fonts.ready;
    render(0);
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    return { total: TL.total, beats: TL.beats, scenes: TL.scenes, windows: TL.windows, foot: FOOT, src: SRC };
  };
  window.__render = async (t) => { render(t); await new Promise((r) => requestAnimationFrame(r)); };

  if (new URLSearchParams(location.search).has("play")) {   // real-time preview in a browser (no audio, no recording)
    document.body.classList.add("preview");
    window.__init().then(() => {
      const t0 = performance.now(), from = +new URLSearchParams(location.search).get("t") || 0;
      const loop = () => { const t = from + (performance.now() - t0) / 1000; render(t); if (t < TL.total) requestAnimationFrame(loop); };
      loop();
    });
  }
})();
