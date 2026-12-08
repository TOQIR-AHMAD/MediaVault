"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};
const icon = (name, cls = "i") => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#${name}`);
  svg.append(use);
  return svg;
};

const state = {
  platforms: [],
  sessionId: null,
  mode: null,          // "profile" | "post"
  platform: null,
  profile: "",
  sourceUrl: "",
  items: [],
  selected: new Set(),
  filter: "all",
  lastIndex: null,     // for shift+click range selection
  job: null,           // { timer, target }
  abort: null,
};

const BRAND_ICONS = Object.fromEntries(
  ["instagram", "tiktok", "facebook", "youtube", "x", "pinterest", "reddit", "tumblr", "bluesky", "vimeo", "flickr"]
    .map((key) => [key, `b-${key}`]),
);
const CAT_ICON = { image: "i-image", reel: "i-reel", video: "i-play" };
const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });

// ------------------------------------------------------------------ formatting

function fmtDuration(sec) {
  if (!sec) return "";
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return (h ? `${h}:${String(m).padStart(2, "0")}` : String(m)) + `:${String(s).padStart(2, "0")}`;
}
function fmtDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return isNaN(d) ? "" : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
function fmtBytes(n) {
  if (!n) return "";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i >= 2 ? 1 : 0)} ${units[i]}`;
}
function fmtAgo(ts) {
  const s = Math.round((Date.now() - ts) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts).toLocaleDateString();
}
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// ------------------------------------------------------------------ helpers

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
    ...options,
  });
  let data = null;
  try { data = await res.json(); } catch { /* not JSON */ }
  if (!res.ok) {
    const detail = data && data.detail;
    throw new Error(typeof detail === "string" ? detail
      : Array.isArray(detail) ? "Please check the link and try again."
      : `Something went wrong (${res.status}).`);
  }
  return data;
}

function toast(message, kind = "", ms = 6000) {
  const t = $("#toast");
  t.textContent = message;
  t.className = `toast ${kind}`;
  t.hidden = false;
  clearTimeout(toast.timer);
  if (ms) toast.timer = setTimeout(() => { t.hidden = true; }, ms);
}

function saveFile(href, name) {
  const a = el("a");
  a.href = href;
  a.download = name || "";
  document.body.append(a);
  a.click();
  a.remove();
}

const thumbUrl = (item) => `/api/thumb/${encodeURIComponent(state.sessionId)}/${encodeURIComponent(item.id)}`;

function categoryOf(item) {
  if (item.kind === "image") return "image";
  if (/\/(reels?|shorts)\//.test(item.page_url || "")) return "reel";
  if (["instagram", "tiktok"].includes(state.platform.key)) return "reel";
  if (item.width && item.height && item.height > item.width) return "reel";
  return "video";
}

// ------------------------------------------------------------------ theme & history

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
  const label = theme === "dark" ? "Light mode" : "Dark mode";
  $("#theme-label").textContent = label;
  $("#theme-bar").setAttribute("aria-label", `Switch to ${label.toLowerCase()}`);
  $("#theme-bar").title = `Switch to ${label.toLowerCase()}`;
}

// Theme switch: the new theme spreads from the click point in a growing circle (View
// Transitions); browsers without that API cross-fade the colours instead.
function switchTheme(event) {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  if (!MOTION) { setTheme(next); return; }
  if (!document.startViewTransition) {
    document.documentElement.classList.add("theme-fade");
    setTheme(next);
    setTimeout(() => document.documentElement.classList.remove("theme-fade"), 500);
    return;
  }
  const r = event.currentTarget.getBoundingClientRect();
  const x = event.clientX || r.left + r.width / 2;      // keyboard: grow from the button
  const y = event.clientY || r.top + r.height / 2;
  const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  document.startViewTransition(() => setTheme(next)).ready.then(() => {
    document.documentElement.animate(
      { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
      { duration: 750, easing: "cubic-bezier(.65, 0, .35, 1)", pseudoElement: "::view-transition-new(root)" },
    );
  });
}

// ------------------------------------------------------------------ cursor
// ttm.supply's cursor: three coloured balls chase the pointer, each following the ball
// ahead of it, and an SVG "goo" filter melts them into one blob. Over links and buttons
// they gather into one big soft blob; over a .blob button they pour into the spot its
// colour fill grows from; over text fields they get out of the way. The system cursor
// stays as it is. Mouse and trackpad only; the numbers are ttm's.
const CURSOR = { sizes: [8, 6, 4.5], follow: [0.4, 0.32, 0.27], big: 30, dim: 0.35, gather: 1.8, sink: [0.15, 0.12, 0.1] };
const CURSOR_TEXT = "input:not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]), textarea, select, [contenteditable]";
const CURSOR_CLICKABLE = "a[href], button:not(:disabled), [role=button], label, summary";

function initCursor() {
  if (!MOTION || !matchMedia("(hover: hover) and (pointer: fine)").matches) return;
  const wrap = el("div", "site-cursor");
  wrap.setAttribute("aria-hidden", "true");
  wrap.innerHTML = '<svg width="0" height="0"><filter id="cursor-goo"><feGaussianBlur in="SourceGraphic" stdDeviation="3.5"/>'
    + '<feColorMatrix values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 22 -9"/></filter></svg>'
    + '<div class="balls"><i></i><i></i><i></i></div>';
  document.body.append(wrap);
  const box = wrap.querySelector(".balls");
  const balls = [...box.children].map((node, i) => {
    node.style.width = node.style.height = `${CURSOR.big * 2}px`;
    return { node, x: -100, y: -100, r: CURSOR.sizes[i], sink: 0 };
  });

  const mouse = { x: -100, y: -100 };
  let seen = false, big = 0, bigAim = 0, shown = 0, showAim = 0, into = null;
  let drawn = "", still = 0, raf = 0, last = 0;

  const frame = (now) => {
    const k = Math.max(0, Math.min(3, (now - last) / 16.667));   // frames' worth of time
    last = now;
    big += (bigAim - big) * Math.min(1, 0.16 * k);
    shown += (showAim - shown) * Math.min(1, 0.25 * k);
    const opacity = (shown * (1 - (1 - CURSOR.dim) * big)).toFixed(3);

    // over a blob button the balls head for the point its fill grows from
    let aim = mouse;
    if (into && !into.isConnected) into = null;
    if (into) {
      const r = into.getBoundingClientRect();
      const bx = parseFloat(into.style.getPropertyValue("--x"));
      const by = parseFloat(into.style.getPropertyValue("--y"));
      aim = { x: r.left + (Number.isNaN(bx) ? r.width / 2 : bx), y: r.top + (Number.isNaN(by) ? r.height : by) };
    }

    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    balls.forEach((b, i) => {
      b.sink += ((into ? 1 : 0) - b.sink) * (1 - Math.pow(1 - CURSOR.sink[i], k));
      const lead = i ? balls[i - 1] : aim;
      const f = CURSOR.follow[i] * (i ? 1 + (CURSOR.gather - 1) * Math.max(big, b.sink) : 1);
      const step = 1 - Math.pow(1 - Math.min(0.95, f), k);
      b.x += (lead.x - b.x) * step;
      b.y += (lead.y - b.y) * step;
      const s = 1 - b.sink;
      b.r = (CURSOR.sizes[i] + ((i ? 0.8 : 1) * CURSOR.big - CURSOR.sizes[i]) * big) * s * s;
      x0 = Math.min(x0, b.x - b.r - 1); y0 = Math.min(y0, b.y - b.r - 1);
      x1 = Math.max(x1, b.x + b.r + 1); y1 = Math.max(y1, b.y + b.r + 1);
    });

    // keep the filtered box just big enough for the balls (and the blur around them)
    const pad = 12;
    x0 = Math.floor(x0 - pad); y0 = Math.floor(y0 - pad);
    const w = Math.ceil(x1 + pad - x0), h = Math.ceil(y1 + pad - y0);
    const sig = `${x0},${y0},${w},${h},${opacity},${balls.map((b) => `${(b.x - x0).toFixed(1)},${(b.y - y0).toFixed(1)},${b.r.toFixed(2)}`).join()}`;
    if (sig !== drawn) {
      drawn = sig;
      still = 0;
      wrap.style.opacity = opacity;
      box.style.transform = `translate(${x0}px, ${y0}px)`;
      box.style.width = `${w}px`;
      box.style.height = `${h}px`;
      for (const b of balls) {
        b.node.style.transform = `translate(${(b.x - x0 - CURSOR.big).toFixed(2)}px, ${(b.y - y0 - CURSOR.big).toFixed(2)}px) scale(${(b.r / CURSOR.big).toFixed(4)})`;
      }
    } else {
      still++;
    }
    raf = still > 20 ? 0 : requestAnimationFrame(frame);   // sleep once settled
  };
  const wake = () => {
    if (raf) return;
    last = performance.now();
    still = 0;
    raf = requestAnimationFrame(frame);
  };

  document.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse") return;
    mouse.x = e.clientX;
    mouse.y = e.clientY;
    if (!seen) {
      seen = true;
      for (const b of balls) { b.x = mouse.x; b.y = mouse.y; }
    }
    const t = e.target instanceof Element ? e.target : document.body;
    const text = t.closest(CURSOR_TEXT);
    into = text ? null : t.closest(".blob:not(:disabled)");
    bigAim = !text && !into && t.closest(CURSOR_CLICKABLE) ? 1 : 0;
    showAim = text ? 0 : 1;
    wake();
  }, { passive: true });
  // the pointer left the window
  document.addEventListener("mouseout", (e) => {
    if (e.relatedTarget) return;
    showAim = 0;
    seen = false;
    into = null;
    wake();
  });
}

function toggleMenu(open) {
  $("#menu-panel").hidden = !open;
  $("#overlay").hidden = !open;
  $("#menu-btn").setAttribute("aria-expanded", String(open));
  if (open) toggleHistory(false);
}

// header blocks and lilac buttons: the colour blob grows from where the pointer comes in
function trackBlobOrigin(event) {
  const r = event.currentTarget.getBoundingClientRect();
  event.currentTarget.style.setProperty("--x", `${event.clientX - r.left}px`);
  event.currentTarget.style.setProperty("--y", `${event.clientY - r.top}px`);
}

// ------------------------------------------------------------------ hero animation
// "Social Media Customers" by Web Hub, from LottieFiles (free under the Lottie Simple
// License), played by lottie-web (vendor/lottie_light.min.js). It loops at its own
// steady pace, stops while it's off screen or the tab is hidden, and holds one still
// frame for visitors who asked for reduced motion.

const MOTION = document.documentElement.classList.contains("motion");
const HERO_ANIM = {
  src: "/anim/social-media-customers.json",
  viewBox: "126 66 1384 1070",   // the scene's extent over the whole loop, cropped out of
                                 // its 1600 × 1200 canvas (keep .hero-anim's aspect-ratio in step)
  still: 300,      // frame shown when motion is reduced
};

async function initHeroAnim() {
  const box = $("#hero-anim");
  if (!box || !window.lottie) return;
  let data;
  try {
    const res = await fetch(HERO_ANIM.src);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    data = await res.json();
  } catch (err) {
    console.warn("hero animation unavailable:", err);
    return;
  }
  const anim = lottie.loadAnimation({
    container: box,
    renderer: "svg",
    loop: true,
    autoplay: false,
    animationData: data,
    rendererSettings: { preserveAspectRatio: "xMidYMid meet", ...(HERO_ANIM.viewBox && { viewBoxSize: HERO_ANIM.viewBox }) },
  });
  anim.setSubframe(false);   // draw the scene's own 30 frames a second, not every screen refresh
  if (!MOTION) {
    anim.goToAndStop(HERO_ANIM.still, true);
    return;
  }
  let onScreen = false;
  const update = () => (onScreen && !document.hidden ? anim.play() : anim.pause());
  new IntersectionObserver(([entry]) => {
    onScreen = entry.isIntersecting;
    update();
  }).observe(box);
  document.addEventListener("visibilitychange", update);
}

// ------------------------------------------------------------------ smooth scroll
// As on ttm.supply, the mouse wheel moves the page in a short eased glide instead of
// steps (Lenis, vendor/lenis.min.js); in-page links glide the same way and stop clear of
// the fixed header (it reads the page's scroll-padding-top). Touch and keyboard scrolling
// stay native, and it's off for visitors who asked for reduced motion.

let lenis = null;

function initSmoothScroll() {
  if (!MOTION || !window.Lenis) return;
  lenis = new Lenis({ autoRaf: true });
  // in-page links (Lenis's own option ignores links that handle their click themselves,
  // like Get Started, so this does it instead)
  document.addEventListener("click", (e) => {
    const link = e.target instanceof Element && e.target.closest('a[href^="#"]');
    if (!link || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    const target = document.getElementById(decodeURIComponent(link.hash.slice(1)));
    if (!target) return;
    e.preventDefault();
    glideTo(target);
    history.pushState(null, "", link.hash);
  });
}

// Scroll the page to an element ("start" or "center"), or to the top with null.
function glideTo(target, block = "start") {
  if (!lenis) {
    if (target) target.scrollIntoView({ behavior: "smooth", block });
    else window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  if (!target) lenis.scrollTo(0);
  else if (block === "center") {
    const r = target.getBoundingClientRect();
    lenis.scrollTo(lenis.scroll + r.top - (window.innerHeight - r.height) / 2);
  } else lenis.scrollTo(target);
}

// ------------------------------------------------------------------ scroll reveal
// As on ttm.supply, content arrives as you scroll to it. The hero's two halves
// ([data-reveal]) stage their own entrances; everything else marked .reveal (titles,
// platform cards, FAQ questions, result tiles, footer) rises in on its own when it
// enters the viewport, with the ones that arrive together staggered left to right,
// top to bottom. Anything already above the viewport (a reload halfway down the page)
// is shown straight away so it's never left invisible.

// ttm.supply's two triggers: most things wait until they're a tenth of the way up the
// screen, but things at the very end of the page (the footer) can never get that far,
// so those come in as soon as they're on screen.
const revealIO = { normal: null, direct: null };

function reveal(nodes, { direct = false } = {}) {
  const io = direct ? revealIO.direct : revealIO.normal;
  for (const node of nodes) {
    if (!MOTION) continue;
    node.classList.add("reveal");
    if (io) io.observe(node); else node.classList.add("inview");
  }
}

function initReveal() {
  if (MOTION && "IntersectionObserver" in window) {
    const arrive = (entries, io) => {
      const arrived = entries
        .filter((e) => e.isIntersecting || e.boundingClientRect.top < 0)
        .sort((a, b) => (a.target.compareDocumentPosition(b.target) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
      let n = 0;
      for (const entry of arrived) {
        const t = entry.target;
        if (entry.isIntersecting) t.style.setProperty("--delay", `${Math.min(n++, 8) * 60}ms`);
        t.classList.add("inview");
        io.unobserve(t);
      }
    };
    revealIO.normal = new IntersectionObserver(arrive, { rootMargin: "0px 0px -10% 0px" });
    revealIO.direct = new IntersectionObserver(arrive, { rootMargin: "0px" });
  }
  const blocks = $$("[data-reveal]");
  if (revealIO.normal) blocks.forEach((b) => revealIO.normal.observe(b));
  else blocks.forEach((b) => b.classList.add("inview"));
  reveal($$(".section > h2, .section > p, .faq details"));
  reveal($$(".foot > *"), { direct: true });
}

// FAQ: the answer slides open and shut instead of snapping, and the "+" turns into an "×".
function initFaq() {
  for (const d of $$(".faq details")) {
    const summary = d.querySelector("summary");
    const answer = d.querySelector("p");
    // opened some other way (find-in-page): keep the icon in step
    d.addEventListener("toggle", () => { if (!d.anim) d.classList.toggle("is-open", d.open); });
    summary.addEventListener("click", (e) => {
      e.preventDefault();
      const open = !d.classList.contains("is-open");
      d.classList.toggle("is-open", open);
      if (!MOTION) { d.open = open; return; }
      const from = d.getBoundingClientRect().height;
      if (d.anim) d.anim.cancel();
      d.open = open;
      const to = d.getBoundingClientRect().height;
      d.open = true;                       // keep the answer rendered while it closes
      d.style.overflow = "hidden";
      d.anim = d.animate({ height: [`${from}px`, `${to}px`] }, { duration: 480, easing: "cubic-bezier(.22, 1, .36, 1)" });
      d.anim.onfinish = () => { d.open = open; d.style.overflow = ""; d.anim = null; };
      if (open) {
        answer.animate([{ opacity: 0, transform: "translateY(-8px)" }, { opacity: 1, transform: "none" }],
          { duration: 420, delay: 90, easing: "cubic-bezier(.22, 1, .36, 1)", fill: "backwards" });
      }
    });
  }
}

// Headline ticker, as on ttm.supply: "your favorite media," rolls over to reels, videos
// and posts. Screen readers get the plain sentence. The box is as wide as the longest
// word, so keep words no wider than "videos,": "photos," is just too wide to share a
// line with "favorite" in the desktop column and would push the ticker onto its own line.
const TICKER_WORDS = ["media,", "reels,", "videos,", "posts,"];

function initTicker() {
  const box = $(".ticker");
  if (!box || !MOTION) return;
  const first = box.firstElementChild;
  box.setAttribute("aria-hidden", "true");
  box.before(el("span", "sr-only", first.textContent));
  const words = TICKER_WORDS.map((w, i) => (i ? el("span", "ticker-word", w) : first));
  words.forEach((w, i) => w.style.setProperty("--s", i ? 1 : 0));
  box.append(...words.slice(1));

  let at = 0;
  const step = () => {
    if (document.hidden) return;
    const out = words[at];
    const next = words[(at + 1) % words.length];
    const parked = words[(at + words.length - 1) % words.length];
    // the word that rolled out last time jumps back below the line, unseen
    parked.classList.add("instant");
    parked.style.setProperty("--s", 1);
    void parked.offsetWidth;
    parked.classList.remove("instant");
    out.style.setProperty("--s", -1);
    next.style.setProperty("--s", 0);
    at = (at + 1) % words.length;
  };
  // first roll once the headline has settled in
  setTimeout(() => { step(); setInterval(step, 2400); }, 2600);
}

// a little scale bump, used when the selection count changes
function bump(node) {
  if (MOTION) node.animate([{ transform: "scale(1)" }, { transform: "scale(1.12)", offset: 0.3 }, { transform: "scale(1)" }], { duration: 450, easing: "ease-out" });
}

function readHistory() {
  try { return JSON.parse(localStorage.getItem("history") || "[]"); } catch { return []; }
}

function addHistory(entry) {
  const list = readHistory().filter((h) => h.url !== entry.url);
  list.unshift({ ...entry, at: Date.now() });
  localStorage.setItem("history", JSON.stringify(list.slice(0, 15)));
}

function renderHistory() {
  const list = readHistory();
  $("#history-empty").hidden = list.length > 0;
  $("#history-clear").hidden = list.length === 0;
  $("#history-list").replaceChildren(...list.map((h) => {
    const li = el("li");
    const btn = el("button");
    btn.type = "button";
    btn.append(el("span", "h-title", h.title), el("span", "h-sub", `${h.sub} · ${fmtAgo(h.at)}`));
    btn.title = h.url;
    btn.addEventListener("click", () => {
      toggleHistory(false);
      $("#url").value = h.url;
      onUrlInput();
      $("#form").requestSubmit();
    });
    li.append(btn);
    return li;
  }));
}

function toggleHistory(open) {
  $("#history").hidden = !open;
  $("#history-btn").setAttribute("aria-expanded", String(open));
  if (open) {
    toggleMenu(false);
    renderHistory();
  }
}

// ------------------------------------------------------------------ platforms

async function loadPlatforms() {
  let data;
  try { data = await api("/api/platforms"); } catch { return; }
  state.platforms = data.platforms.map((p) => ({ ...p, re: new RegExp(p.hosts, "i") }));
  $("#platform-list").replaceChildren(...state.platforms.map((p) => {
    const li = el("li");
    li.append(BRAND_ICONS[p.key] ? icon(BRAND_ICONS[p.key], "b") : el("span", "letter", p.name[0]));
    const text = el("div");
    text.append(el("strong", null, p.name));
    // sites that keep profiles behind a login still share single public posts
    const status = !p.login_needed ? el("span", null, "Works without login")
      : p.logged_in ? el("span", "ok", "Logged in ✓")
      : el("span", "lock", `Single ${p.without_login} only`);
    text.append(status);
    li.append(text);
    return li;
  }));
  reveal($$("#platform-list li"));
  onUrlInput();
}

// ------------------------------------------------------------------ item-count picker
// A styled dropdown in place of the native <select>, which stays (hidden) as the value
// holder. Listbox pattern: arrows/Home/End move, Enter/Space pick, Escape closes.

function initPicker() {
  const select = $("#limit");
  const wrap = el("div", "picker");
  const btn = el("button", "picker-btn");
  btn.type = "button";
  btn.id = "limit-btn";
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  btn.setAttribute("aria-labelledby", "limit-label limit-btn");
  const value = el("span", "picker-value");
  btn.append(value);
  btn.insertAdjacentHTML("beforeend", '<svg class="i chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>');

  const list = el("ul", "picker-list");
  list.id = "limit-list";
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-labelledby", "limit-label");
  list.tabIndex = -1;
  list.hidden = true;
  const options = [...select.options].map((o, i) => {
    const li = el("li", null, o.textContent);
    li.id = `limit-opt-${i}`;
    li.setAttribute("role", "option");
    li.dataset.value = o.value;
    li.style.setProperty("--i", i);
    return li;
  });
  list.append(...options);
  wrap.append(btn, list);
  select.after(wrap);
  select.hidden = true;

  let active = 0;
  const sync = () => {
    options.forEach((li) => li.setAttribute("aria-selected", String(li.dataset.value === select.value)));
    value.textContent = select.selectedOptions[0]?.textContent || "";
  };
  const highlight = (i) => {
    active = (i + options.length) % options.length;
    options.forEach((li, k) => li.classList.toggle("active", k === active));
    list.setAttribute("aria-activedescendant", options[active].id);
    options[active].scrollIntoView({ block: "nearest" });
  };
  const open = () => {
    list.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    highlight(Math.max(0, options.findIndex((li) => li.dataset.value === select.value)));
    list.focus();
  };
  const close = (refocus = true) => {
    if (list.hidden) return;
    list.hidden = true;
    btn.setAttribute("aria-expanded", "false");
    if (refocus) btn.focus();
  };
  const pick = (i) => {
    select.value = options[i].dataset.value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    sync();
    close();
  };

  btn.addEventListener("click", () => (list.hidden ? open() : close()));
  btn.addEventListener("keydown", (e) => {
    if (["ArrowDown", "ArrowUp"].includes(e.key)) { e.preventDefault(); open(); }
  });
  list.addEventListener("keydown", (e) => {
    const keys = {
      ArrowDown: () => highlight(active + 1),
      ArrowUp: () => highlight(active - 1),
      Home: () => highlight(0),
      End: () => highlight(options.length - 1),
      Enter: () => pick(active),
      " ": () => pick(active),
      Escape: () => close(),
      Tab: () => close(false),
    };
    if (!keys[e.key]) return;
    if (e.key !== "Tab") e.preventDefault();
    e.stopPropagation();   // Escape closes only the picker, not the menu as well
    keys[e.key]();
  });
  list.addEventListener("pointermove", (e) => {
    const li = e.target.closest("li");
    if (li) highlight(options.indexOf(li));
  });
  list.addEventListener("click", (e) => {
    const li = e.target.closest("li");
    if (li) pick(options.indexOf(li));
  });
  document.addEventListener("pointerdown", (e) => { if (!wrap.contains(e.target)) close(false); });
  list.addEventListener("focusout", (e) => { if (!wrap.contains(e.relatedTarget)) close(false); });
  sync();
}

function platformFor(url) {
  try {
    const host = new URL(/^https?:\/\//i.test(url) ? url : `https://${url}`).hostname;
    return state.platforms.find((p) => p.re.test(host)) || null;
  } catch {
    return null;
  }
}

function onUrlInput() {
  const value = $("#url").value.trim();
  const p = platformFor(value);
  let hint = "";
  if (p) {
    hint = p.hint || "";
    // (the site's own hint is about profiles, which need a login here)
    if (p.login_needed && !p.logged_in) hint = `${p.name}: paste a link to a single post. Profiles need a login, but ${p.without_login} work without one.`;
  } else if (value.length > 8 && /\./.test(value) && state.platforms.length) {
    hint = "This site isn't supported yet. See the list of supported platforms below.";
  }
  $("#hint").textContent = hint;
}

// ------------------------------------------------------------------ fetching

function setLoading(on) {
  const go = $("#go");
  go.disabled = on;
  go.lastChild.textContent = on ? " Fetching…" : " Fetch Media";
  $("#status").hidden = !on;
  clearInterval(setLoading.timer);
  if (!on) return;
  const started = Date.now();
  const p = platformFor($("#url").value.trim());
  const note = p && p.key === "instagram"
    ? "Instagram limits how fast posts can be read, so this can take a minute."
    : "Big profiles can take a minute.";
  const tick = () => { $("#status-sub").textContent = `${Math.round((Date.now() - started) / 1000)}s · ${note}`; };
  tick();
  setLoading.timer = setInterval(tick, 1000);
}

async function onSubmit(event) {
  event.preventDefault();
  const url = $("#url").value.trim();
  if (!url || state.abort) return;
  const limit = Number($("#limit").value);
  localStorage.setItem("limit", String(limit));

  $("#error").hidden = true;
  $("#warn").hidden = true;
  state.abort = new AbortController();
  setLoading(true);
  glideTo($("#status"), "center");
  try {
    const data = await api("/api/extract", {
      method: "POST",
      body: JSON.stringify({ url, limit }),
      signal: state.abort.signal,
    });
    show(data);
    addHistory({
      url,
      title: data.mode === "post" ? `${data.platform.name} post by @${data.profile}` : `@${data.profile}`,
      sub: `${data.platform.name} · ${plural(data.items.length, "item")}`,
    });
  } catch (err) {
    if (err.name !== "AbortError") {
      $("#error").textContent = err.message;
      $("#error").hidden = false;
    }
  } finally {
    setLoading(false);
    state.abort = null;
  }
}

function show(data) {
  Object.assign(state, {
    sessionId: data.session_id,
    mode: data.mode,
    platform: data.platform,
    profile: data.profile,
    sourceUrl: data.source_url,
    items: data.items,
    selected: new Set(),
    filter: "all",
    lastIndex: null,
  });
  state.items.forEach((i) => { i.cat = categoryOf(i); });
  $$(".filters button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.filter === "all")));

  if (data.warnings && data.warnings.length) {
    $("#warn").textContent = `Some items could not be read:\n${data.warnings.slice(0, 3).join("\n")}`;
    $("#warn").hidden = false;
  }

  const isPost = data.mode === "post";
  $("#post").hidden = !isPost;
  if (isPost) renderPost();

  // the grid is for profiles, and for posts that hold several files
  const showGrid = !isPost || data.items.length > 1;
  $("#results").hidden = !showGrid;
  if (showGrid) {
    renderProfileHeader(data, isPost);
    renderGrid();
  }
  updateQueue();
  glideTo(isPost ? $("#post") : $("#results"));
  loadSizes();
}

async function loadSizes() {
  const sid = state.sessionId;
  if (state.items.every((i) => i.size)) return;
  let data;
  try {
    data = await api("/api/sizes", { method: "POST", body: JSON.stringify({ session_id: sid }) });
  } catch { return; }
  if (sid !== state.sessionId) return;  // a newer list is showing
  for (const item of state.items) {
    const size = data.sizes[item.id];
    if (!size) continue;
    item.size = size;
    const card = $(`.card[data-id="${CSS.escape(item.id)}"]`);
    if (card) card.querySelector(".meta").replaceWith(makeMeta(item));
  }
  updateQueue();
  if (state.mode === "post") renderPostFacts();
}

// ------------------------------------------------------------------ profile header + grid

function renderProfileHeader(data, isPost) {
  const n = data.items.length;
  $("#results-title").textContent = isPost ? `${plural(n, "file")} in this post` : `@${data.profile}`;
  $("#results-sub").textContent = isPost ? "Pick the ones you want, or download them all above."
    : `${plural(n, "item")} loaded • ${data.platform.name}`;
  $("#profile-link").href = data.source_url;
  $("#more-note").hidden = !data.limit_reached;
  $("#more-note").textContent = "Only the newest items were loaded. Pick a bigger number next to the link and fetch again to get more.";

  const img = $("#avatar-img");
  const letter = $("#avatar-letter");
  letter.textContent = (data.profile || "?").replace(/^@/, "")[0]?.toUpperCase() || "?";
  letter.hidden = false;
  img.hidden = true;
  img.onload = () => { img.hidden = false; letter.hidden = true; };
  img.onerror = () => { img.hidden = true; letter.hidden = false; };
  img.removeAttribute("src");
  if (data.has_avatar) img.src = `/api/avatar/${encodeURIComponent(data.session_id)}?v=${Date.now()}`;
}

function visibleItems() {
  return state.filter === "all" ? state.items : state.items.filter((i) => i.cat === state.filter);
}

function makeMeta(item) {
  const meta = el("span", "meta");
  const label = item.size ? fmtBytes(item.size)
    : item.duration ? fmtDuration(item.duration)
    : item.cat === "image" ? "Photo" : item.cat === "reel" ? "Reel" : "Video";
  meta.append(icon(CAT_ICON[item.cat]), document.createTextNode(label));
  return meta;
}

function makeCard(item, index) {
  const card = el("div", "card");
  card.setAttribute("role", "checkbox");
  card.setAttribute("tabindex", "0");
  card.setAttribute("aria-checked", String(state.selected.has(item.id)));
  card.setAttribute("aria-label", `${item.cat} ${index + 1}${item.title ? `: ${item.title.slice(0, 80)}` : ""}`);
  card.title = item.title ? item.title.slice(0, 300) : "";
  card.dataset.id = item.id;
  card.dataset.index = String(index);

  const ph = el("span", "ph");
  ph.append(icon(CAT_ICON[item.cat]));
  if (item.has_thumb) {
    const img = el("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = "";
    img.src = thumbUrl(item);
    img.onerror = () => img.replaceWith(ph);
    card.append(img);
  } else {
    card.append(ph);
  }
  card.append(el("span", "cb"), makeMeta(item));
  if (item.part) card.append(el("span", "part", item.part));
  if (item.page_url) {
    const a = el("a", "open");
    a.href = item.page_url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.title = "Open original";
    a.setAttribute("aria-label", "Open original");
    a.append(icon("i-external"));
    a.addEventListener("click", (e) => e.stopPropagation());
    card.append(a);
  }
  return card;
}

function renderGrid() {
  const frag = document.createDocumentFragment();
  const visible = visibleItems();
  visible.forEach((item, i) => frag.append(makeCard(item, i)));
  $("#grid").replaceChildren(frag);
  reveal($$("#grid .card"));
  $("#empty-filter").hidden = visible.length > 0;

  const counts = { all: state.items.length, image: 0, reel: 0, video: 0 };
  state.items.forEach((i) => { counts[i.cat]++; });
  $$(".filters button").forEach((b) => { b.querySelector("b").textContent = counts[b.dataset.filter]; });
  updateQueue();
}

function setChecked(id, on) {
  if (on) state.selected.add(id); else state.selected.delete(id);
  const card = $(`.card[data-id="${CSS.escape(id)}"]`);
  if (card) card.setAttribute("aria-checked", String(on));
}

function toggleCard(card, shift) {
  const index = Number(card.dataset.index);
  const on = !state.selected.has(card.dataset.id);
  if (shift && state.lastIndex != null) {
    const [a, b] = [Math.min(state.lastIndex, index), Math.max(state.lastIndex, index)];
    visibleItems().slice(a, b + 1).forEach((item) => setChecked(item.id, on));
  } else {
    setChecked(card.dataset.id, on);
  }
  state.lastIndex = index;
  updateQueue();
}

function selectedItems() {
  return state.items.filter((i) => state.selected.has(i.id));  // keeps on-screen order
}

function updateQueue() {
  const chosen = selectedItems();
  const n = chosen.length;
  $("#sel-count").textContent = `${plural(n, "item")} selected`;
  if (n !== updateQueue.last) bump($("#sel-count"));
  updateQueue.last = n;

  const known = chosen.filter((i) => i.size);
  const total = known.reduce((sum, i) => sum + i.size, 0);
  $("#sel-size").textContent = !n ? "Tick the items you want"
    : known.length ? `≈ ${fmtBytes(total)}${known.length < n ? "+" : ""}` : "";

  $("#queue-stack").replaceChildren(...chosen.slice(0, 3).map((item) => {
    if (!item.has_thumb) return el("span");
    const img = el("img");
    img.alt = "";
    img.src = thumbUrl(item);
    img.onerror = () => img.replaceWith(el("span"));
    return img;
  }));

  const visible = visibleItems();
  const picked = visible.filter((i) => state.selected.has(i.id)).length;
  const all = $("#select-all");
  all.checked = visible.length > 0 && picked === visible.length;
  all.indeterminate = picked > 0 && picked < visible.length;

  const busy = !!state.job;
  $("#download-zip").disabled = busy || n === 0;
  $("#download-each").disabled = busy || n === 0;
  $("#clear").disabled = n === 0;
  $("#post-download").disabled = busy;
}

// ------------------------------------------------------------------ single post

function postLabel(items) {
  const first = items[0];
  if (items.length > 1) return `Post · ${plural(items.length, "file")}`;
  if (first.cat === "image") return "Photo";
  if (first.cat === "reel") return state.platform.key === "youtube" ? "Short" : "Reel";
  return "Video";
}

function renderPost() {
  const items = state.items;
  const first = items[0];
  const img = $("#post-img");
  const ph = $("#post-ph");
  ph.replaceChildren(icon(CAT_ICON[first.cat]));
  ph.hidden = true;
  img.hidden = false;
  img.onerror = () => { img.hidden = true; ph.hidden = false; };
  if (first.has_thumb) img.src = thumbUrl(first); else img.onerror();

  const badge = $("#post-badge");
  badge.replaceChildren(icon(CAT_ICON[first.cat]), document.createTextNode(
    items.length > 1 ? `${items.length} files` : first.duration ? fmtDuration(first.duration) : postLabel(items)));

  $("#post-kicker").textContent = `${state.platform.name} · ${postLabel(items)}`;
  $("#post-author").textContent = `@${first.author || state.profile}`;
  renderPostFacts();

  const stats = [["views", first.views], ["likes", first.likes], ["comments", first.comments]]
    .filter(([, n]) => n != null)
    .map(([label, n]) => {
      const li = el("li");
      li.append(el("strong", null, compact.format(n)), document.createTextNode(label));
      return li;
    });
  $("#post-stats").replaceChildren(...stats);
  $("#post-stats").hidden = !stats.length;

  const caption = $("#post-caption");
  caption.textContent = first.title || "No caption.";
  caption.classList.add("clamped");
  $("#caption-more").textContent = "Show more";
  requestAnimationFrame(() => { $("#caption-more").hidden = caption.scrollHeight <= caption.clientHeight + 2; });

  const label = items.length > 1 ? `Download all ${items.length}`
    : first.kind === "video" ? "Download video" : "Download photo";
  $$("#post-download .roll > span").forEach((s) => { s.textContent = label; });
  const open = $("#post-open");
  open.hidden = !first.page_url;
  if (first.page_url) open.href = first.page_url;
}

function renderPostFacts() {
  const items = state.items;
  const first = items[0];
  const facts = [];
  if (first.date) facts.push(fmtDate(first.date));
  if (first.duration) facts.push(fmtDuration(first.duration));
  if (first.width && first.height) facts.push(`${first.width}×${first.height}`);
  if (items.length > 1) {
    const v = items.filter((i) => i.kind === "video").length;
    facts.push(`${plural(items.length - v, "photo")}, ${plural(v, "video")}`);
  }
  const total = items.reduce((sum, i) => sum + (i.size || 0), 0);
  if (total) facts.push(fmtBytes(total));
  $("#post-facts").replaceChildren(...facts.map((f) => el("li", null, f)));
}

// ------------------------------------------------------------------ downloading

function jobUi(target) {
  const box = target === "post" ? $("#post-job") : $("#queue-job");
  return {
    box,
    actions: target === "post" ? $("#post-actions") : $("#queue-actions"),
    bar: box.querySelector(".progress"),
    fill: box.querySelector(".progress-fill"),
    text: box.querySelector(".job-text"),
  };
}

function setProgress(ui, done, total, text, indeterminate = false) {
  ui.fill.style.width = `${total ? Math.round((done / total) * 100) : 0}%`;
  ui.bar.classList.toggle("indeterminate", indeterminate);
  ui.text.textContent = text;
}

async function startDownload(ids, { zip = true, target = "queue" } = {}) {
  if (!ids.length || state.job) return;
  let job;
  try {
    job = await api("/api/download", {
      method: "POST",
      body: JSON.stringify({ session_id: state.sessionId, item_ids: ids, zip }),
    });
  } catch (err) {
    toast(err.message, "bad");
    return;
  }
  const ui = jobUi(target);
  ui.actions.hidden = true;
  ui.box.hidden = false;
  setProgress(ui, 0, job.total, `Starting… 0 / ${job.total}`);
  state.job = { target, timer: setInterval(() => pollJob(job.id, ui), 800) };
  updateQueue();
}

async function pollJob(jobId, ui) {
  let job;
  try {
    job = await api(`/api/download/${encodeURIComponent(jobId)}`);
  } catch (err) {
    finishJob(ui);
    toast(err.message, "bad");
    return;
  }
  if (job.status === "queued") setProgress(ui, 0, job.total, "Waiting for another download to finish…", true);
  else if (job.status === "running") setProgress(ui, job.done, job.total, `Downloading ${job.done} / ${job.total}…`);
  else if (job.status === "zipping") setProgress(ui, 1, 1, "Packing your ZIP…", true);
  else if (job.status === "done") {
    finishJob(ui);
    deliver(jobId, job);
  } else if (job.status === "error") {
    finishJob(ui);
    const why = job.failed.length ? `\n${job.failed[0].error}` : "";
    toast(`${job.error || "Download failed."}${why}`, "bad", 15000);
  }
}

function deliver(jobId, job) {
  const base = `/api/download/${encodeURIComponent(jobId)}`;
  let msg;
  if (job.files.length > 1) {
    job.files.forEach((f, n) => setTimeout(() => saveFile(`${base}/files/${f.index}`, f.name), n * 700));
    msg = `Saving ${job.files.length} files… If your browser asks, allow multiple downloads.`;
  } else {
    saveFile(`${base}/file`, job.filename);
    msg = `Saved ${job.filename} (${fmtBytes(job.size)})`;
  }
  if (job.failed.length) {
    msg += `\n\n${job.failed.length} of ${job.total} could not be downloaded:\n` +
      job.failed.slice(0, 3).map((f) => `• ${f.title.slice(0, 60)}: ${f.error}`).join("\n");
  }
  toast(msg, job.failed.length ? "bad" : "ok", job.failed.length ? 15000 : 7000);
}

function finishJob(ui) {
  if (state.job) clearInterval(state.job.timer);
  state.job = null;
  ui.box.hidden = true;
  ui.actions.hidden = false;
  updateQueue();
}

// ------------------------------------------------------------------ wiring

function init() {
  setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
  const saved = localStorage.getItem("limit");
  if (saved && [...$("#limit").options].some((o) => o.value === saved)) $("#limit").value = saved;
  initPicker();

  $("#theme").addEventListener("click", switchTheme);
  $("#theme-bar").addEventListener("click", switchTheme);
  $("#menu-btn").addEventListener("click", () => toggleMenu($("#menu-panel").hidden));
  $("#overlay").addEventListener("click", () => toggleMenu(false));
  $$("#menu-panel a").forEach((a) => a.addEventListener("click", () => toggleMenu(false)));
  $("#get-started").addEventListener("click", (e) => {
    e.preventDefault();
    toggleMenu(false);
    glideTo(null);
    $("#url").focus({ preventScroll: true });
  });
  $$(".blob").forEach((b) => {
    b.addEventListener("pointerenter", trackBlobOrigin);
    b.addEventListener("pointerleave", trackBlobOrigin);
  });
  $("#history-btn").addEventListener("click", (e) => { e.stopPropagation(); toggleHistory($("#history").hidden); });
  $("#history-clear").addEventListener("click", () => { localStorage.removeItem("history"); renderHistory(); });
  document.addEventListener("click", (e) => { if (!e.target.closest(".history-wrap")) toggleHistory(false); });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    toggleHistory(false);
    toggleMenu(false);
  });

  $("#form").addEventListener("submit", onSubmit);
  $("#url").addEventListener("input", onUrlInput);
  $("#cancel").addEventListener("click", () => state.abort && state.abort.abort());

  $("#grid").addEventListener("click", (e) => {
    const card = e.target.closest(".card");
    if (card) toggleCard(card, e.shiftKey);
  });
  $("#grid").addEventListener("keydown", (e) => {
    const card = e.target.closest(".card");
    if (card && (e.key === " " || e.key === "Enter")) {
      e.preventDefault();
      toggleCard(card, e.shiftKey);
    }
  });

  $$(".filters button").forEach((btn) => btn.addEventListener("click", () => {
    state.filter = btn.dataset.filter;
    state.lastIndex = null;
    $$(".filters button").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
    renderGrid();
  }));
  $("#select-all").addEventListener("change", (e) => {
    visibleItems().forEach((i) => setChecked(i.id, e.target.checked));
    state.lastIndex = null;
    updateQueue();
  });
  $("#clear").addEventListener("click", () => {
    [...state.selected].forEach((id) => setChecked(id, false));
    state.lastIndex = null;
    updateQueue();
  });

  $("#download-zip").addEventListener("click", () => startDownload(selectedItems().map((i) => i.id)));
  $("#download-each").addEventListener("click", () => startDownload(selectedItems().map((i) => i.id), { zip: false }));
  $("#post-download").addEventListener("click", () => startDownload(state.items.map((i) => i.id), { target: "post" }));
  $("#caption-more").addEventListener("click", () => {
    const clamped = $("#post-caption").classList.toggle("clamped");
    $("#caption-more").textContent = clamped ? "Show more" : "Show less";
  });

  initSmoothScroll();
  initHeroAnim();
  initReveal();
  initFaq();
  initTicker();
  initCursor();
  loadPlatforms();
}

init();
