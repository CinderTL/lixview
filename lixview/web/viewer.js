// Lix View page script. The GTK side loads viewer.html?id=…&kind=…&name=…
// and calls window.lix.setTheme / zoom / find from its menus and shortcuts.

const q = new URLSearchParams(location.search);
const doc = {
  id: q.get("id"),
  kind: q.get("kind"),
  name: q.get("name") || "",
  ext: (q.get("ext") || "").toLowerCase(),
  size: Number(q.get("size") || 0),
};
const DOC_URL = `../doc/${doc.id}`;

const $ = (id) => document.getElementById(id);
const view = $("view");
const root = document.documentElement;

function el(tag, cls, html) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (html != null) e.innerHTML = html;
  return e;
}
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const loaded = {};
function loadScript(name) {
  return (loaded[name] ||= new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = `vendor/${name}`;
    s.onload = ok;
    s.onerror = () => fail(new Error(`Could not load ${name}`));
    document.head.append(s);
  }));
}
async function fetchOk(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`Could not read the file (${r.status})`);
  return r;
}
const fetchBuffer = async (url = DOC_URL) => (await fetchOk(url)).arrayBuffer();
const fetchText = async (url = DOC_URL) => new TextDecoder("utf-8").decode(await fetchBuffer(url));
function humanSize(n) {
  const u = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return i ? `${n.toFixed(1)} ${u[i]}` : `${n} B`;
}
function setLoading(text) {
  const l = $("loading");
  if (!l) return;
  if (text === false) l.remove();
  else $("loading-text").textContent = text;
}
function showMessage(title, body) {
  setLoading(false);
  view.replaceChildren(el("div", "message", `<h2>${esc(title)}</h2><p>${body}</p>`));
}
function chip(text) {
  const c = $("chip");
  c.textContent = text;
  c.hidden = !text;
}

/* ---------------- theme, zoom, find, dock, contents ---------------- */

let ctl = {}; // the active renderer's hooks: zoom(dir), onTheme(), invertable, paged

function setTheme(dark) {
  root.dataset.theme = dark ? "dark" : "light";
  ctl.onTheme?.(dark);
}
setTheme(q.get("theme") === "dark");

let cssZoom = 1;
function defaultZoom(dir, target) {
  cssZoom = dir === 0 ? 1 : Math.min(4, Math.max(0.3, cssZoom * (dir > 0 ? 1.1 : 1 / 1.1)));
  target.style.zoom = cssZoom;
  zoomLabel(cssZoom);
}
function zoomLabel(z) {
  $("zoom-label").textContent = `${Math.round(z * 100)}%`;
}

const dock = $("dock");
let idleTimer;
function wakeDock() {
  dock.classList.remove("idle");
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => {
    if (!dock.matches(":hover") && !dock.contains(document.activeElement)) dock.classList.add("idle");
  }, 2600);
}
document.addEventListener("mousemove", wakeDock, { passive: true });

function setupDock({ pages = false, invert = false, zoom = true }) {
  dock.hidden = false;
  for (const id of ["prev-btn", "next-btn", "pager"]) $(id).hidden = !pages;
  for (const id of ["zoom-out", "zoom-label", "zoom-in"]) $(id).hidden = !zoom;
  $("invert-btn").hidden = $("invert-sep").hidden = !invert;
  $("page-sep").hidden = !pages || !zoom;
  wakeDock();
}
function setInvert(on) {
  root.classList.toggle("invert", on);
  $("invert-btn").classList.toggle("on", on);
  $("invert-btn").title = on ? "Show original page colours" : "Dark pages";
}
$("invert-btn").onclick = () => setInvert(!root.classList.contains("invert"));
$("zoom-in").onclick = () => lix.zoom(1);
$("zoom-out").onclick = () => lix.zoom(-1);
$("zoom-label").onclick = () => lix.zoom(0);
$("prev-btn").onclick = () => ctl.step?.(-1);
$("next-btn").onclick = () => ctl.step?.(1);
$("page-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    ctl.goto?.(parseInt(e.target.value, 10) - 1);
    e.target.blur();
  }
});

function setToc(items) {
  if (!items?.length) return;
  const list = $("toc-list");
  list.replaceChildren();
  for (const it of items) {
    const li = el("li");
    const b = el("button");
    b.textContent = it.title;
    b.style.paddingLeft = `${10 + it.depth * 14}px`;
    b.onclick = () => { it.go(); $("toc").hidden = true; };
    li.append(b);
    list.append(li);
  }
  $("toc-btn").hidden = false;
  $("toc-btn").onclick = () => { $("toc").hidden = !$("toc").hidden; };
}

function openFind() {
  $("findbar").hidden = false;
  $("find-input").select();
  $("find-input").focus();
}
function findNext(back) {
  const text = $("find-input").value;
  if (!text) return;
  if (ctl.findNext) ctl.findNext(text, back);
  else window.find(text, false, back, true, false, false, false);
}
$("find-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") findNext(e.shiftKey);
  if (e.key === "Escape") closeFind();
});
$("find-next").onclick = () => findNext(false);
$("find-prev").onclick = () => findNext(true);
$("find-close").onclick = () => closeFind();
function closeFind() {
  $("findbar").hidden = true;
  view.focus();
}

document.addEventListener("keydown", (e) => {
  if (e.target.tagName === "INPUT" && e.target.type !== "range") return;
  if (!e.ctrlKey && !e.altKey && !e.metaKey && ctl.key?.(e)) { e.preventDefault(); return; }
  if (e.key === "Escape") { $("toc").hidden = true; closeFind(); }
  if (ctl.step && !e.ctrlKey && !e.altKey) {
    if (e.key === "ArrowRight" || (ctl.book && e.key === " ")) { ctl.step(1); e.preventDefault(); }
    if (e.key === "ArrowLeft") { ctl.step(-1); e.preventDefault(); }
  }
});
view.addEventListener("wheel", (e) => {
  if (!e.ctrlKey) return;
  e.preventDefault();
  lix.zoom(e.deltaY < 0 ? 1 : -1);
}, { passive: false });

window.lix = {
  setTheme,
  zoom(dir) { ctl.zoom ? ctl.zoom(dir) : defaultZoom(dir, view.firstElementChild || view); },
  find() { if (!ctl.noFind) openFind(); },
};

/* ---------------- PDF (also .ai and LibreOffice conversions) ---------------- */

async function renderPdf(url, { slides = false } = {}) {
  const pdfjs = await import("./vendor/pdfjs/pdf.min.mjs");
  const abs = (p) => new URL(p, location.href).href;
  pdfjs.GlobalWorkerOptions.workerSrc = abs("vendor/pdfjs/pdf.worker.min.mjs");
  const pdf = await pdfjs.getDocument({
    url: abs(url),
    cMapUrl: abs("vendor/pdfjs/cmaps/"),
    cMapPacked: true,
    standardFontDataUrl: abs("vendor/pdfjs/standard_fonts/"),
    wasmUrl: abs("vendor/pdfjs/wasm/"),
    iccUrl: abs("vendor/pdfjs/iccs/"),
    isEvalSupported: false,
    enableXfa: false,
    disableRange: true,
    disableStream: true,
  }).promise;

  const n = pdf.numPages;
  const first = (await pdf.getPage(1)).getViewport({ scale: 1 });
  const sizes = Array.from({ length: n }, () => ({ w: first.width, h: first.height }));
  const wrap = el("div", "pages");
  const pages = sizes.map((_, i) => {
    const d = el("div", "page");
    d.dataset.i = i;
    wrap.append(d);
    return d;
  });
  setLoading(false);
  view.replaceChildren(wrap);

  let fit = true;
  let scale = 1;
  // Per page: `scale` the canvas on screen was drawn at, `task` the render in flight.
  const state = pages.map(() => ({ scale: 0, task: null, text: null }));
  const fitScale = () => Math.min((view.clientWidth - 48) / sizes[0].w, slides ? 2.4 : 1.6);
  const MAX_PIXELS = 16e6; // canvas size cap; very high zoom levels trade sharpness for speed

  // Pages near the viewport are queued; one renders at a time, closest to the screen first.
  const near = new Set();
  let busy = false;
  let renderTimer = 0;
  function schedule(delay = 0) {
    clearTimeout(renderTimer);
    renderTimer = setTimeout(pump, delay);
  }
  async function pump() {
    if (busy) return;
    const mid = view.scrollTop + view.clientHeight / 2;
    let best = -1, bestDist = Infinity;
    for (const i of near) {
      if (state[i].scale === scale) continue;
      const d = pages[i];
      const dist = Math.abs(d.offsetTop + d.offsetHeight / 2 - mid);
      if (dist < bestDist) { best = i; bestDist = dist; }
    }
    if (best < 0) return;
    busy = true;
    try { await render(best); } finally { busy = false; }
    pump();
  }

  async function render(i) {
    const s = state[i];
    const want = scale;
    const page = await pdf.getPage(i + 1);
    const vp = page.getViewport({ scale: want });
    const dpr = Math.min(window.devicePixelRatio || 1, Math.sqrt(MAX_PIXELS / (vp.width * vp.height)));
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(vp.width * dpr);
    canvas.height = Math.floor(vp.height * dpr);
    const task = page.render({
      canvas,
      canvasContext: canvas.getContext("2d", { alpha: false }),
      viewport: vp,
      transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null,
    });
    s.task = task;
    try {
      await task.promise;
    } catch {
      return; // cancelled: scrolled far away
    }
    s.task = null;
    if (want !== scale || !near.has(i)) return; // zoom changed or page left while drawing
    s.scale = want;
    s.text?.cancel();
    const tl = el("div", "textLayer");
    pages[i].replaceChildren(canvas, tl); // swap in one step: the old canvas stays until now
    const layer = new pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container: tl, viewport: vp });
    s.text = layer;
    layer.render().catch(() => {});
  }

  function release(i) {
    const s = state[i];
    s.task?.cancel();
    s.text?.cancel();
    s.task = s.text = null;
    s.scale = 0;
    pages[i].replaceChildren();
  }

  // Queue pages within one screen; free canvases only once a page is four screens away.
  const nearIo = new IntersectionObserver((entries) => {
    for (const e of entries) {
      const i = Number(e.target.dataset.i);
      if (e.isIntersecting) near.add(i); else near.delete(i);
    }
    schedule();
  }, { root: view, rootMargin: "100% 0px" });
  const farIo = new IntersectionObserver((entries) => {
    for (const e of entries) if (!e.isIntersecting) release(Number(e.target.dataset.i));
  }, { root: view, rootMargin: "400% 0px" });

  function sizePage(i) {
    const d = pages[i];
    d.style.width = `${Math.floor(sizes[i].w * scale)}px`;
    d.style.height = `${Math.floor(sizes[i].h * scale)}px`;
    d.style.setProperty("--total-scale-factor", scale);
  }
  // Resize every page box; drawn canvases stretch until their sharp re-render lands.
  function layout(delay = 0) {
    if (fit) scale = fitScale();
    zoomLabel(scale);
    for (let i = 0; i < n; i++) sizePage(i);
    schedule(delay);
  }
  wrap.style.setProperty("--scale-round-x", "1px");
  wrap.style.setProperty("--scale-round-y", "1px");
  layout();
  pages.forEach((d) => { nearIo.observe(d); farIo.observe(d); });

  // Real page sizes arrive in small idle batches so they never compete with drawing.
  (async () => {
    for (let i = 1; i < n; i++) {
      if (i % 20 === 0) await new Promise((r) => setTimeout(r, 30));
      const vp = (await pdf.getPage(i + 1)).getViewport({ scale: 1 });
      if (vp.width !== sizes[i].w || vp.height !== sizes[i].h) {
        sizes[i] = { w: vp.width, h: vp.height };
        sizePage(i);
        state[i].scale = 0;
      }
    }
    schedule();
  })();

  const current = () => {
    const y = view.scrollTop + view.clientHeight / 3;
    let lo = 0, hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (pages[mid].offsetTop <= y) lo = mid; else hi = mid - 1;
    }
    return lo;
  };
  const goto = (i) => {
    i = Math.max(0, Math.min(n - 1, i | 0));
    view.scrollTop = pages[i].offsetTop - 16;
  };
  $("page-total").textContent = `/ ${n}`;
  let pagerFrame = 0;
  const updatePager = () => {
    if (pagerFrame) return;
    pagerFrame = requestAnimationFrame(() => {
      pagerFrame = 0;
      if (document.activeElement !== $("page-input")) $("page-input").value = current() + 1;
    });
  };
  view.addEventListener("scroll", updatePager, { passive: true });
  updatePager();

  const keepPosition = (fn) => {
    const ratio = view.scrollTop / Math.max(1, view.scrollHeight);
    fn();
    view.scrollTop = ratio * view.scrollHeight;
  };
  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (fit) keepPosition(() => layout()); }, 120);
  });

  ctl = {
    goto,
    step: (d) => goto(current() + d),
    zoom(dir) {
      keepPosition(() => {
        if (dir === 0) fit = true;
        else { fit = false; scale = Math.min(5, Math.max(0.25, scale * (dir > 0 ? 1.15 : 1 / 1.15))); }
        layout(180); // wait for the zoom gesture to settle before re-drawing
      });
    },
  };
  setupDock({ pages: true, invert: true });
  setInvert(root.dataset.theme === "dark" && !slides);
  chip("");

  pdf.getOutline().then(async (outline) => {
    const items = [];
    const walk = (list, depth) => {
      for (const o of list || []) {
        items.push({
          title: o.title, depth,
          go: async () => {
            let dest = o.dest;
            if (typeof dest === "string") dest = await pdf.getDestination(dest);
            if (Array.isArray(dest)) goto(typeof dest[0] === "number" ? dest[0] : await pdf.getPageIndex(dest[0]));
          },
        });
        walk(o.items, depth + 1);
      }
    };
    walk(outline, 0);
    setToc(items);
  }).catch(() => {});
}

/* ---------------- Markdown ---------------- */

const LANGS = {
  js: "javascript", mjs: "javascript", cjs: "javascript", jsx: "javascript", ts: "typescript", tsx: "typescript",
  py: "python", pyw: "python", rb: "ruby", rs: "rust", go: "go", java: "java", kt: "kotlin", kts: "kotlin",
  c: "c", h: "c", cc: "cpp", cpp: "cpp", cxx: "cpp", hpp: "cpp", hh: "cpp", cs: "csharp", swift: "swift",
  php: "php", pl: "perl", lua: "lua", r: "r", scala: "scala", dart: "dart", hs: "haskell", ex: "elixir", exs: "elixir",
  erl: "erlang", clj: "clojure", vim: "vim", sh: "bash", bash: "bash", zsh: "bash", fish: "bash", ps1: "powershell",
  bat: "dos", cmd: "dos", sql: "sql", html: "xml", htm: "xml", xml: "xml", svg: "xml", plist: "xml", xsl: "xml",
  css: "css", scss: "scss", less: "less", json: "json", jsonc: "json", geojson: "json", yaml: "yaml", yml: "yaml",
  toml: "ini", ini: "ini", cfg: "ini", conf: "ini", properties: "properties", desktop: "ini", service: "ini",
  dockerfile: "dockerfile", makefile: "makefile", mk: "makefile", cmake: "cmake", gradle: "gradle", tex: "latex",
  diff: "diff", patch: "diff", md: "markdown", graphql: "graphql", proto: "protobuf", nix: "nix", zig: "zig",
  vue: "xml", svelte: "xml", m: "objectivec", mm: "objectivec", f90: "fortran", jl: "julia", asm: "x86asm", s: "x86asm",
};
const langFor = (ext, name) => LANGS[ext] || LANGS[name.toLowerCase()] || null;
const AUTO_LANGS = ["bash", "shell", "python", "javascript", "typescript", "json", "xml", "css", "yaml", "ini", "sql",
  "c", "cpp", "java", "go", "rust", "diff", "markdown", "plaintext"];

async function markdownToHtml(md) {
  await Promise.all([loadScript("marked.js"), loadScript("purify.js"), loadScript("highlight.js")]);
  const html = marked.parse(md, { gfm: true, breaks: false });
  return DOMPurify.sanitize(html, { USE_PROFILES: { html: true }, FORBID_TAGS: ["style", "form"], FORBID_ATTR: ["style"] });
}
function polishProse(host) {
  for (const code of host.querySelectorAll("pre code")) {
    const m = code.className.match(/language-([\w+-]+)/);
    if (m && hljs.getLanguage(m[1])) code.innerHTML = hljs.highlight(code.textContent, { language: m[1] }).value;
    // Guessing tries every language it is given; a short list keeps long READMEs quick.
    else if (code.textContent.length < 8000) code.innerHTML = hljs.highlightAuto(code.textContent, AUTO_LANGS).value;
  }
  for (const img of host.querySelectorAll("img[src]")) {
    const src = img.getAttribute("src");
    img.addEventListener("error", () => img.replaceWith(Object.assign(el("span"), { textContent: img.alt ? `[${img.alt}]` : "" })));
    if (!/^(https?:|data:|blob:|\/\/)/i.test(src)) img.src = `../rel/${doc.id}/${encodeURIComponent(decodeURIComponent(src))}`;
  }
  for (const a of host.querySelectorAll("input[type=checkbox]")) a.disabled = true;
  const items = [];
  const used = {};
  for (const h of host.querySelectorAll("h1, h2, h3, h4")) {
    let slug = h.textContent.trim().toLowerCase().replace(/[^\w\- ]+/g, "").replace(/\s+/g, "-") || "section";
    if (used[slug]) slug += `-${used[slug]++}`; else used[slug] = 1;
    h.id = slug;
    items.push({ title: h.textContent, depth: Number(h.tagName[1]) - 1, go: () => h.scrollIntoView({ behavior: "smooth" }) });
  }
  if (items.length > 2) { setToc(items); setupDock({ zoom: true }); }
}

async function renderMarkdown() {
  let text = await fetchText();
  const article = el("article", "prose");
  const fm = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n/);
  if (fm) {
    text = text.slice(fm[0].length);
    const f = el("div", "front-matter");
    f.textContent = fm[1];
    article.append(f);
  }
  article.insertAdjacentHTML("beforeend", await markdownToHtml(text));
  polishProse(article);
  setLoading(false);
  view.replaceChildren(article);
}

/* ---------------- source code / text / JSON / notebooks ---------------- */

const BIG_TEXT = 32 * 1024 * 1024;
const MAX_LINES = 1_000_000; // per section: WebKit can't lay out a page much taller than this
const LONG_LINE = 10_000; // longer lines (minified files) are cut on screen

// Split highlighted HTML into lines without breaking spans across them.
function splitHighlighted(html) {
  const out = [];
  const stack = [];
  let line = "";
  const re = /<span[^>]*>|<\/span>|\n/g;
  let last = 0, m;
  while ((m = re.exec(html))) {
    line += html.slice(last, m.index);
    last = re.lastIndex;
    if (m[0] === "\n") {
      out.push(line + "</span>".repeat(stack.length));
      line = stack.join("");
    } else if (m[0] === "</span>") { stack.pop(); line += m[0]; }
    else { stack.push(m[0]); line += m[0]; }
  }
  out.push(line + html.slice(last));
  return out;
}

const cutLine = (s) => (s.length > LONG_LINE ? s.slice(0, LONG_LINE) : s);
const cutNote = (s) => (s.length > LONG_LINE ? `<span class="cut"> … ${(s.length - LONG_LINE).toLocaleString()} more characters</span>` : "");

// Lines live in chunks of CHUNK lines. Only the chunks on screen exist in the DOM, placed
// absolutely over one tall spacer, so a million-line file costs a few dozen elements and
// layout never walks the rest. `lines` is the plain text (for find), `htmlFor(a, b)`
// returns the markup of lines a..b-1.
let codeObservers = [];
function codeView(lines, htmlFor, { wrap = false, notes = [], base = 0 } = {}) {
  const CHUNK = 100;
  for (const o of codeObservers) o.disconnect(); // the previous section's
  const box = el("div", "code" + (wrap ? " wrap" : ""));
  box.style.setProperty("--gut", `calc(${Math.max(3, String(base + lines.length).length)}ch + 28px)`);
  const spacer = el("div", "lines");
  box.append(spacer);
  setLoading(false);
  view.replaceChildren(...notes, box);
  // Measure 100 real lines: WebKit rounds line boxes, so the CSS line-height drifts.
  const probe = el("pre", "", Array(100).fill("0".repeat(100)).join("\n"));
  box.append(probe);
  const rect = probe.getBoundingClientRect();
  const lh = rect.height / 100 || 21.6;
  const charW = rect.width / 100 || 8;
  probe.remove();

  // Chunk heights as a Fenwick tree: wrapped chunks change height once drawn, and every
  // chunk below has to move.
  const n = Math.ceil(lines.length / CHUNK);
  const H = new Float64Array(n);
  const fen = new Float64Array(n + 1);
  const add = (i, d) => { for (i++; i <= n; i += i & -i) fen[i] += d; };
  const prefix = (i) => { let t = 0; for (; i > 0; i -= i & -i) t += fen[i]; return t; }; // top of chunk i
  let total = 0;
  for (let i = 0; i < n; i++) {
    H[i] = (Math.min(lines.length, (i + 1) * CHUNK) - i * CHUNK) * lh;
    add(i, H[i]);
    total += H[i];
  }
  let topBit = 1;
  while (topBit * 2 <= n) topBit *= 2;
  function chunkAt(y) { // the chunk covering y, measured from the spacer's top
    let pos = 0;
    for (let step = topBit; step; step >>= 1) {
      if (pos + step <= n && fen[pos + step] <= y) { pos += step; y -= fen[pos]; }
    }
    return Math.min(pos, n - 1);
  }
  spacer.style.height = `${total}px`;

  // Width for horizontal scrolling: absolute chunks don't stretch the box, so size it from
  // the longest line drawn so far.
  let width = 0;
  const live = new Map(); // chunk index -> element
  function fill(i) {
    const a = i * CHUNK, b = Math.min(lines.length, a + CHUNK);
    const html = htmlFor(a, b);
    const c = el("div", "chunk");
    c.style.top = `${prefix(i)}px`;
    if (wrap) {
      c.style.counterReset = `ln ${base + a}`;
      c.innerHTML = html.map((l) => `<span class="ln">${l || " "}</span>`).join("");
    } else {
      const nums = [];
      for (let k = base + a + 1; k <= base + b; k++) nums.push(k);
      // The parser drops a newline right after <pre>; lead with one so an empty first line survives.
      c.innerHTML = `<pre class="gut">${nums.join("\n")}</pre><pre class="src">\n${html.join("\n")}</pre>`;
      let longest = 0;
      for (let k = a; k < b; k++) longest = Math.max(longest, Math.min(lines[k].length, LONG_LINE + 40));
      if (longest * charW > width) {
        width = longest * charW;
        spacer.style.width = `calc(var(--gut) + ${Math.ceil(width) + 48}px)`;
      }
    }
    spacer.append(c);
    live.set(i, c);
    return c;
  }
  // Wrapped chunks are measured once drawn; chunks below move, and if the change is above
  // the screen the scroll position follows so the text you're reading stays put.
  function settleHeights(drawn) {
    if (!wrap || !drawn.length) return;
    const firstOnScreen = chunkAt(view.scrollTop - spacer.offsetTop);
    let shift = 0, moved = false;
    for (const [i, c] of drawn) {
      const h = c.offsetHeight;
      if (Math.abs(h - H[i]) < 0.5) continue;
      add(i, h - H[i]);
      total += h - H[i];
      if (i < firstOnScreen) shift += h - H[i];
      H[i] = h;
      moved = true;
    }
    if (!moved) return;
    spacer.style.height = `${total}px`;
    for (const [i, c] of live) c.style.top = `${prefix(i)}px`;
    if (shift) view.scrollTop += shift;
  }

  // Once per frame while scrolling: drop chunks far from the screen and draw the ones on it.
  // The chunks around it wait until scrolling pauses, so a fast scrollbar drag only builds
  // what is under it.
  let frame = 0, settle = 0;
  function fillRange(a, b) {
    const drawn = [];
    for (let i = Math.max(0, a); i <= Math.min(n - 1, b); i++) if (!live.has(i)) drawn.push([i, fill(i)]);
    settleHeights(drawn);
  }
  function update() {
    frame = 0;
    if (!n) return;
    const top = view.scrollTop - spacer.offsetTop;
    const first = chunkAt(Math.max(0, top)), last = chunkAt(Math.max(0, top + view.clientHeight));
    for (const [i, c] of live) {
      if (i < first - 6 || i > last + 6) { c.remove(); live.delete(i); }
    }
    fillRange(first, last);
    clearTimeout(settle);
    settle = setTimeout(() => fillRange(first - 2, last + 2), 150);
  }
  const onScroll = () => { if (!frame) frame = requestAnimationFrame(update); };
  view.addEventListener("scroll", onScroll, { passive: true });
  codeObservers = [{ disconnect: () => { view.removeEventListener("scroll", onScroll); clearTimeout(settle); } }];
  update();

  // Ctrl+F searches the text, not the DOM, since most lines aren't in the DOM.
  let hit = null; // {line, col}
  function topLine() {
    if (!n) return 0;
    const y = Math.max(0, view.scrollTop - spacer.offsetTop);
    const i = chunkAt(y);
    return Math.min(lines.length - 1, i * CHUNK + Math.floor((y - prefix(i)) / lh));
  }
  function search(text, back) {
    const needle = text.toLowerCase();
    const n = lines.length;
    if (!n) return null;
    let line = hit ? hit.line : topLine();
    let from = hit ? (back ? hit.col - 1 : hit.col + 1) : (back ? Infinity : 0);
    for (let k = 0; k <= n; k++) {
      const s = lines[line].toLowerCase();
      const col = back ? (from < 0 ? -1 : s.lastIndexOf(needle, from)) : s.indexOf(needle, from);
      if (col >= 0) return { line, col };
      line = back ? (line - 1 + n) % n : (line + 1) % n;
      from = back ? Infinity : 0;
    }
    return null;
  }
  function reveal({ line, col }, len) {
    const i = Math.floor(line / CHUNK);
    if (!live.has(i)) fillRange(i, i);
    const c = live.get(i);
    const k = line - i * CHUNK;
    const target = wrap ? c.children[k] : c.querySelector(".src");
    view.scrollTop = spacer.offsetTop + prefix(i) + (wrap ? target.offsetTop : k * lh) - view.clientHeight / 3;
    // Select the match: walk text nodes to the character offset.
    let skip = col;
    if (!wrap) {
      const all = target.textContent;
      let at = 0;
      for (let i = 0; i < k; i++) at = all.indexOf("\n", at) + 1;
      skip += at;
    }
    if (col + len > LONG_LINE) return;
    const walk = document.createTreeWalker(target, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let node, started = false, left = len;
    while ((node = walk.nextNode())) {
      const L = node.length;
      if (!started) {
        if (skip >= L) { skip -= L; continue; }
        range.setStart(node, skip);
        started = true;
        if (skip + left <= L) { range.setEnd(node, skip + left); break; }
        left -= L - skip;
      } else {
        if (left <= L) { range.setEnd(node, left); break; }
        left -= L;
      }
    }
    if (!started) return;
    // A highlight, not the selection: WebKit drops a selection made while the find box has focus.
    if (window.Highlight && CSS.highlights) CSS.highlights.set("lix-find", new Highlight(range));
    else { const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range); }
  }
  ctl.findNext = (text, back) => {
    const found = search(text, back);
    if (!found) { chip(`No matches for “${text}”`); setTimeout(() => chip(""), 2000); return; }
    hit = found;
    reveal(found, text.length);
  };
  $("find-input").oninput = () => (hit = null);
  return box;
}

// Reindent JSON without parsing it into objects: linear, little memory, and it copes
// with truncated or slightly broken files and JSON Lines.
function jsonLines(text) {
  const out = [];
  const pads = [""];
  const pad = (d) => (pads[d] ??= "  ".repeat(d));
  let line = "", depth = 0, i = 0;
  const n = text.length;
  const isDelim = (c) => c === 44 || c === 58 || c === 123 || c === 125 || c === 91 || c === 93 || c === 34 || c <= 32;
  while (i < n) {
    const c = text.charCodeAt(i);
    if (c === 34) { // string
      let j = i + 1;
      while (j < n) {
        const d = text.charCodeAt(j);
        if (d === 92) j += 2;
        else if (d === 34 || d === 10) break; // a newline means the string was never closed
        else j++;
      }
      const end = text.charCodeAt(j) === 34 ? j + 1 : j;
      line += text.slice(i, end);
      i = end;
    } else if (c === 123 || c === 91) { // { [
      let j = i + 1;
      while (j < n && text.charCodeAt(j) <= 32) j++;
      if (text.charCodeAt(j) === c + 2) { line += text[i] + text[j]; i = j + 1; continue; } // {} []
      out.push(line + text[i]);
      depth++;
      line = pad(depth);
      i++;
    } else if (c === 125 || c === 93) { // } ]
      if (line.trim()) out.push(line);
      depth = Math.max(0, depth - 1);
      line = pad(depth) + text[i];
      i++;
    } else if (c === 44) { out.push(line + ","); line = pad(depth); i++; }
    else if (c === 58) { line += ": "; i++; }
    else if (c <= 32) {
      if (c === 10 && depth === 0 && line.trim()) { out.push(line); line = ""; } // JSON Lines
      i++;
    } else {
      let j = i + 1;
      while (j < n && !isDelim(text.charCodeAt(j))) j++;
      line += text.slice(i, j);
      i = j;
    }
  }
  if (line.trim()) out.push(line);
  return out;
}

// Files past MAX_LINES are shown one section at a time, with buttons to move between them.
function longView(lines, htmlFor, opts = {}) {
  const sections = Math.max(1, Math.ceil(lines.length / MAX_LINES));
  const show = (k) => {
    const a = k * MAX_LINES, b = Math.min(lines.length, a + MAX_LINES);
    const notes = [];
    const parts = [];
    if (doc.size > BIG_TEXT) parts.push(`showing the first ${humanSize(BIG_TEXT)} of ${humanSize(doc.size)}`);
    if (sections > 1) parts.push(`lines ${(a + 1).toLocaleString()}–${b.toLocaleString()} of ${lines.length.toLocaleString()}`);
    if (parts.length) {
      const note = el("div", "note", `Large file: ${parts.join(", ")}.`);
      if (sections > 1) {
        for (const [label, to] of [["Previous lines", k - 1], ["Next lines", k + 1]]) {
          if (to < 0 || to >= sections) continue;
          const b2 = el("button", "link");
          b2.textContent = label;
          b2.onclick = () => { show(to); view.scrollTop = 0; };
          note.append(" ", b2);
        }
      }
      notes.push(note);
    }
    codeView(lines.slice(a, b), (x, y) => htmlFor(a + x, a + y), { ...opts, notes, base: a });
  };
  show(0);
}

async function renderCode() {
  const big = doc.size > BIG_TEXT;
  const text = await fetchText(big ? `../head/${doc.id}?n=${BIG_TEXT}` : DOC_URL);
  const lang = langFor(doc.ext, doc.name);
  const prose = !lang && ["txt", "text", "nfo", "me", ""].includes(doc.ext) && text.length < 1_000_000;
  if (prose) {
    setLoading(false);
    const a = el("article", "prose plain");
    a.textContent = text;
    view.replaceChildren(a);
    return;
  }
  const lines = text.split("\n");
  if (lines.length > 1 && lines.at(-1) === "") lines.pop();
  const minified = lines.some((l) => l.length > LONG_LINE);
  let html = null;
  // Highlighting needs the whole file at once (comments span lines), so only for normal sizes.
  if (lang && text.length < 1_500_000 && !minified) {
    await loadScript("highlight.js");
    if (hljs.getLanguage(lang)) html = splitHighlighted(hljs.highlight(text, { language: lang, ignoreIllegals: true }).value);
  }
  const htmlFor = html ? (a, b) => html.slice(a, b) : (a, b) => lines.slice(a, b).map((l) => esc(cutLine(l)) + cutNote(l));
  longView(lines, htmlFor, { wrap: doc.ext === "log" });
  chip(`${lines.length.toLocaleString()} lines${lang ? ` · ${lang}` : ""}`);
}

async function renderJson() {
  if (doc.ext === "ipynb" && doc.size < 64 << 20) return renderNotebook();
  const big = doc.size > BIG_TEXT;
  setLoading("Formatting…");
  const text = await fetchText(big ? `../head/${doc.id}?n=${BIG_TEXT}` : DOC_URL);
  const lines = jsonLines(text);
  await loadScript("highlight.js");
  // JSON tokens never span lines once reindented, so each chunk is highlighted on its own.
  const htmlFor = (a, b) => {
    const part = lines.slice(a, b);
    if (part.some((l) => l.length > LONG_LINE)) return part.map((l) => esc(cutLine(l)) + cutNote(l));
    return splitHighlighted(hljs.highlight(part.join("\n"), { language: "json", ignoreIllegals: true }).value);
  };
  longView(lines, htmlFor);
  chip(`${lines.length.toLocaleString()} lines · json`);
}

async function renderNotebook() {
  const nb = JSON.parse(await fetchText());
  const lang = nb.metadata?.kernelspec?.language || nb.metadata?.language_info?.name || "python";
  const article = el("article", "prose");
  const join = (s) => (Array.isArray(s) ? s.join("") : s || "");
  await loadScript("highlight.js");
  for (const cell of nb.cells || []) {
    const c = el("section", "cell");
    const src = join(cell.source);
    if (cell.cell_type === "markdown") {
      c.innerHTML = await markdownToHtml(src);
    } else if (cell.cell_type === "code") {
      c.append(el("div", "tag", `In [${cell.execution_count ?? " "}]`));
      const pre = el("pre");
      const code = el("code", `language-${lang}`);
      code.textContent = src;
      pre.append(code);
      c.append(pre);
      for (const o of cell.outputs || []) {
        const box = el("div", "out");
        const data = o.data || {};
        if (data["image/png"]) box.append(Object.assign(new Image(), { src: `data:image/png;base64,${join(data["image/png"]).trim()}` }));
        else if (data["image/jpeg"]) box.append(Object.assign(new Image(), { src: `data:image/jpeg;base64,${join(data["image/jpeg"]).trim()}` }));
        else box.textContent = join(o.text) || join(data["text/plain"]) || (o.ename ? `${o.ename}: ${o.evalue}` : "");
        if (box.childNodes.length || box.textContent) c.append(box);
      }
    } else {
      const pre = el("pre");
      pre.textContent = src;
      c.append(pre);
    }
    article.append(c);
  }
  polishProse(article);
  setLoading(false);
  view.replaceChildren(article);
}

/* ---------------- HTML ---------------- */

async function renderHtml() {
  const text = await fetchText();
  const frame = el("iframe", "html");
  frame.setAttribute("sandbox", ""); // no scripts, no forms, no same-origin
  frame.srcdoc = text;
  setLoading(false);
  view.replaceChildren(frame);
  ctl = { noFind: true, zoom: (d) => defaultZoom(d, frame) };
  setupDock({ zoom: true });
}

/* ---------------- DOCX ---------------- */

async function renderDocx() {
  await loadScript("jszip.js");
  await loadScript("docx-preview.js");
  const host = el("div", "docx-host");
  view.replaceChildren(host);
  view.prepend($("loading") || "");
  await docx.renderAsync(await fetchBuffer(), host, null, {
    className: "docx", inWrapper: true, ignoreWidth: false, ignoreHeight: false, ignoreFonts: false,
    breakPages: true, renderHeaders: true, renderFooters: true, renderFootnotes: true, renderEndnotes: true,
    renderComments: false, useBase64URL: true, experimental: true,
  });
  for (const a of host.querySelectorAll("a[href^='javascript:' i]")) a.removeAttribute("href");
  setLoading(false);
  ctl = { zoom: (d) => defaultZoom(d, host) };
  setupDock({ invert: true });
  setInvert(root.dataset.theme === "dark");
}

/* ---------------- spreadsheets ---------------- */

const MAX_ROWS = 400_000, MAX_COLS = 300; // 400k rows of 27 px is about as tall as WebKit lays out
let sheetToken = 0;

async function renderSheet() {
  await loadScript("xlsx.js");
  const wb = XLSX.read(await fetchBuffer(), { type: "array", cellDates: true, cellNF: true, dense: false });
  const wrap = el("div", "sheet-wrap");
  const tabs = el("div", "tabs");
  const buttons = wb.SheetNames.map((name, i) => {
    const b = el("button");
    b.textContent = name;
    b.onclick = () => show(i);
    tabs.append(b);
    return b;
  });

  function show(i) {
    buttons.forEach((b, j) => b.classList.toggle("on", i === j));
    const ws = wb.Sheets[wb.SheetNames[i]];
    if (!ws || !ws["!ref"]) { wrap.innerHTML = `<div class="message"><h2>Empty sheet</h2></div>`; chip(""); return; }
    const r = XLSX.utils.decode_range(ws["!ref"]);
    const lastR = Math.min(r.e.r, r.s.r + MAX_ROWS - 1);
    const lastC = Math.min(r.e.c, r.s.c + MAX_COLS - 1);
    const span = {};
    const cover = new Map(); // covered cell -> its merge, to restart merges cut by the window
    for (const m of ws["!merges"] || []) {
      span[`${m.s.r},${m.s.c}`] = [m.e.r - m.s.r + 1, m.e.c - m.s.c + 1];
      for (let y = m.s.r; y <= m.e.r; y++) for (let x = m.s.c; x <= m.e.c; x++) if (y !== m.s.r || x !== m.s.c) cover.set(`${y},${x}`, m);
    }
    const cols = ws["!cols"] || [];
    let h = "<table class=grid><thead><tr><th class=rh></th>";
    for (let c = r.s.c; c <= lastC; c++) {
      const w = cols[c]?.wpx;
      h += `<th${w ? ` style="min-width:${Math.round(w)}px"` : ""}>${XLSX.utils.encode_col(c)}</th>`;
    }
    // Only rows near the screen exist; row groups above and below stand in for the rest.
    // A sticky row number on every row of a big sheet made each scroll frame crawl.
    h += "</tr></thead><tbody class=pad><tr><td></td></tr></tbody><tbody class=rows></tbody><tbody class=pad><tr><td></td></tr></tbody></table>";
    const cellHtml = (y, x, rows, cols2) => {
      const cell = ws[XLSX.utils.encode_cell({ r: y, c: x })];
      const attrs = (rows > 1 || cols2 > 1 ? ` rowspan=${rows} colspan=${cols2}` : "") + (cell?.t === "n" ? " class=num" : "");
      let text = cell ? (cell.w ?? (cell.v instanceof Date ? cell.v.toLocaleDateString() : cell.v ?? "")) : "";
      if (text === "" && cell?.f) text = `=${cell.f}`; // formula saved without a cached result
      return `<td${attrs}${cell?.f ? ` title="=${esc(cell.f)}"` : ""}>${esc(text)}</td>`;
    };
    const rowHtml = (y, top, bottom) => {
      let t = `<tr><th class=rh>${y + 1}</th>`;
      for (let x = r.s.c; x <= lastC; x++) {
        const k = `${y},${x}`;
        const sp = span[k];
        if (cover.has(k)) {
          const m = cover.get(k); // a merge that starts above the window restarts on its first row
          if (y === top && m.s.c === x) t += cellHtml(m.s.r, x, Math.min(m.e.r, bottom) - y + 1, m.e.c - m.s.c + 1);
          continue;
        }
        t += cellHtml(y, x, sp ? Math.min(sp[0], bottom - y + 1) : 1, sp ? sp[1] : 1);
      }
      return t + "</tr>";
    };
    wrap.innerHTML = h;
    wrap.scrollTop = wrap.scrollLeft = 0;
    const table = wrap.querySelector("table");
    const [padTop, rowsBody, padBottom] = table.tBodies;
    const sheet = ++sheetToken;
    const count = lastR - r.s.r + 1;
    let from = -1, to = -1, rowH = 27;
    const draw = (a, b) => {
      from = a; to = b;
      let t = "";
      for (let y = a; y <= b; y++) t += rowHtml(r.s.r + y, r.s.r + a, r.s.r + b);
      rowsBody.innerHTML = t;
      padTop.rows[0].style.height = `${a * rowH}px`;
      padBottom.rows[0].style.height = `${(count - 1 - b) * rowH}px`;
    };
    // Column widths come from the first rows drawn, then stay fixed, so redrawing the
    // window never shifts columns.
    draw(0, Math.min(count - 1, 199));
    const widths = [...table.querySelectorAll("thead th")].map((th) => Math.ceil(th.getBoundingClientRect().width));
    table.insertAdjacentHTML("afterbegin", `<colgroup>${widths.map((w) => `<col style="width:${w}px">`).join("")}</colgroup>`);
    table.style.width = `${widths.reduce((a, b) => a + b, 0)}px`;
    table.style.tableLayout = "fixed";
    rowH = rowsBody.offsetHeight / (to - from + 1) || 27;
    draw(0, Math.min(count - 1, Math.ceil(wrap.clientHeight / rowH) + 20));
    let frame = 0;
    wrap.onscroll = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        if (sheet !== sheetToken) return;
        rowH = rowsBody.offsetHeight / (to - from + 1) || rowH; // follows zoom
        const head = rowsBody.offsetTop - from * rowH; // where row 0 would sit
        const first = Math.floor((wrap.scrollTop - head) / rowH);
        const last = Math.ceil((wrap.scrollTop + wrap.clientHeight - head) / rowH);
        if (first >= from + 5 && last <= to - 5) return; // still well inside the drawn rows
        draw(Math.max(0, first - 20), Math.min(count - 1, last + 20));
      });
    };
    const clipped = r.e.r > lastR || r.e.c > lastC;
    chip(`${(r.e.r - r.s.r + 1).toLocaleString()} rows × ${r.e.c - r.s.c + 1} columns${clipped ? ` · showing first ${MAX_ROWS.toLocaleString()} rows` : ""}`);
  }

  setLoading(false);
  document.body.classList.add("sheet-mode");
  view.replaceChildren(wrap, ...(wb.SheetNames.length > 1 || doc.kind === "sheet" ? [tabs] : []));
  if (["csv", "tsv"].includes(doc.ext)) { tabs.remove(); wrap.style.bottom = "0"; }
  show(0);
  ctl = { zoom: (d) => defaultZoom(d, wrap) };
}

/* ---------------- images, PSD ---------------- */

function stage(node, { w, h }) {
  const s = el("div", "stage");
  let cur = {};
  function show(n, dims, size = doc.size) {
    cur = { node: n, ...dims };
    n.addEventListener("click", () => s.classList.toggle("actual"));
    s.classList.remove("actual");
    s.classList.toggle("pixel", !!(dims.w && dims.h && dims.w <= 64 && dims.h <= 64));
    s.replaceChildren(n);
    zoomLabel(1);
    chip(dims.w && dims.h ? `${dims.w} × ${dims.h} px · ${humanSize(size)}` : humanSize(size));
  }
  show(node, { w, h });
  setLoading(false);
  view.replaceChildren(s);
  ctl = {
    zoom(dir) {
      const n = cur.node;
      if (dir === 0) { s.classList.remove("actual"); n.style.width = ""; zoomLabel(1); return; }
      s.classList.add("actual");
      const next = Math.max(16, n.getBoundingClientRect().width * (dir > 0 ? 1.2 : 1 / 1.2));
      n.style.width = `${next}px`;
      if (cur.w) zoomLabel(next / cur.w);
    },
  };
  setupDock({ zoom: true });
  return show;
}

async function decodeImage(src, alt) {
  const img = new Image();
  img.decoding = "async";
  img.alt = alt;
  img.src = src;
  await img.decode();
  return img;
}

async function renderImage(src) {
  let img;
  try {
    img = await decodeImage(src, doc.name);
  } catch {
    throw new Error("This image could not be decoded");
  }
  const show = stage(img, { w: img.naturalWidth, h: img.naturalHeight });
  if (!q.get("pip")) gallery(show).catch(console.error);
}

// Every image in the folder: arrows to browse, Space for a slideshow, F for fullscreen.
async function gallery(show) {
  const { items, index } = await (await fetchOk(`../siblings/${doc.id}`)).json();
  if (items.length < 2) return;
  const srcOf = (it) => (it.kind === "rawimage" ? `../png/${it.id}` : `../doc/${it.id}`);
  let i = index, token = 0, timer = null, delay = 4000;

  async function go(n) {
    n = (n + items.length) % items.length;
    const it = items[n], my = ++token;
    let img;
    try {
      img = await decodeImage(srcOf(it), it.name);
    } catch {
      if (my === token) chip(`Can't decode ${it.name}`);
      return;
    }
    if (my !== token) return;
    i = n;
    img.classList.add("fade-in");
    show(img, { w: img.naturalWidth, h: img.naturalHeight }, it.size);
    $("page-input").value = i + 1;
    post({ cmd: "current", id: it.id });
    new Image().src = srcOf(items[(i + 1) % items.length]); // warm the next one
  }
  function slideshow(on = !timer) {
    clearInterval(timer);
    timer = on ? setInterval(() => go(i + 1), delay) : null;
    $("show-btn").classList.toggle("on", on);
    $("show-btn").title = on ? "Stop slideshow (Space)" : "Slideshow (Space)";
    chip(on ? `Slideshow · ${delay / 1000} s per image · Space to stop` : "");
    if (on) dock.classList.add("idle");
  }
  ctl.step = (d) => { go(i + d); if (timer) slideshow(true); };
  ctl.goto = (n) => go(n);
  ctl.key = (e) => {
    if (e.key === " ") slideshow();
    else if (e.key === "f" || e.key === "F") toggleFullscreen(root);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(items.length - 1);
    else if (timer && (e.key === "+" || e.key === "-")) { delay = Math.min(30000, Math.max(1000, delay + (e.key === "+" ? 1000 : -1000))); slideshow(true); }
    else return false;
    return true;
  };
  $("page-total").textContent = `/ ${items.length}`;
  $("page-input").value = i + 1;
  $("prev-btn").title = "Previous image (←)";
  $("next-btn").title = "Next image (→)";
  $("show-btn").onclick = () => slideshow();
  $("fs-btn").onclick = () => toggleFullscreen(root);
  setupDock({ pages: true, zoom: true });
  $("show-btn").hidden = $("fs-btn").hidden = $("show-sep").hidden = false;
}

function toggleFullscreen(node) {
  if (document.fullscreenElement || document.webkitFullscreenElement) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
  else (node.requestFullscreen || node.webkitRequestFullscreen).call(node);
}

async function renderPsd() {
  await loadScript("ag-psd.js");
  const buf = await fetchBuffer();
  let psd = agPsd.readPsd(buf, { skipLayerImageData: true, skipThumbnail: true });
  let canvas = psd.canvas;
  if (!canvas) {
    // No flattened preview saved in the file: stack the visible layers ourselves.
    psd = agPsd.readPsd(buf, { skipThumbnail: true });
    canvas = document.createElement("canvas");
    canvas.width = psd.width;
    canvas.height = psd.height;
    const ctx = canvas.getContext("2d");
    const draw = (layers) => {
      for (const l of layers || []) {
        if (l.hidden) continue;
        if (l.children) draw(l.children);
        else if (l.canvas) { ctx.globalAlpha = l.opacity ?? 1; ctx.drawImage(l.canvas, l.left || 0, l.top || 0); }
      }
    };
    draw(psd.children);
  }
  canvas.style.width = "auto";
  stage(canvas, { w: psd.width, h: psd.height });
  const layers = (psd.children || []).length;
  chip(`${psd.width} × ${psd.height} px${layers ? ` · ${layers} layers` : ""} · ${humanSize(doc.size)}`);
}

/* ---------------- EPUB ---------------- */

async function renderEpub() {
  await loadScript("jszip.js");
  await loadScript("epub.js");
  const book = ePub(await fetchBuffer());
  const shell = el("div", "book");
  const frame = el("div", "book-frame");
  const left = el("div", "edge left");
  const right = el("div", "edge right");
  shell.append(frame, left, right);
  view.replaceChildren(shell);
  view.style.overflow = "hidden";

  const rendition = book.renderTo(frame, { width: "100%", height: "100%", flow: "paginated", spread: "auto", allowScriptedContent: false });
  const base = { "font-family": "var(--serif)", "line-height": "1.7 !important", "text-align": "justify", hyphens: "auto" };
  rendition.themes.register("light", { body: { ...base, color: "#1f1f23 !important", background: "transparent !important" }, a: { color: "#3a6fd8 !important" } });
  rendition.themes.register("dark", {
    body: { ...base, color: "#dcd9d4 !important", background: "transparent !important" },
    "p, span, div, li, h1, h2, h3, h4, h5, h6, blockquote, td, th": { color: "inherit !important", background: "transparent !important" },
    a: { color: "#8ab4f8 !important" },
    img: { filter: "brightness(.9)" },
  });
  rendition.themes.override("font-family", "Literata, 'Source Serif 4', 'Noto Serif', Georgia, serif");
  let font = 108;
  const applyTheme = (dark) => rendition.themes.select(dark ? "dark" : "light");
  applyTheme(root.dataset.theme === "dark");
  rendition.themes.fontSize(`${font}%`);

  const key = `epub:${doc.name}:${doc.size}`;
  let saved = null;
  try { saved = localStorage.getItem(key); } catch { /* storage unavailable */ }
  await rendition.display(saved || undefined);
  setLoading(false);

  const step = (d) => (d > 0 ? rendition.next() : rendition.prev());
  left.onclick = () => step(-1);
  right.onclick = () => step(1);
  rendition.on("keyup", (e) => { if (e.key === "ArrowRight") step(1); if (e.key === "ArrowLeft") step(-1); });
  rendition.on("relocated", (loc) => {
    try { localStorage.setItem(key, loc.start.cfi); } catch { /* storage unavailable */ }
    const pct = book.locations.length() ? Math.round(book.locations.percentageFromCfi(loc.start.cfi) * 100) : null;
    $("page-input").value = pct ?? "";
    $("page-total").textContent = pct != null ? "%" : "";
  });

  ctl = {
    book: true,
    noFind: true,
    step,
    goto: (pct) => book.locations.length() && rendition.display(book.locations.cfiFromPercentage(Math.max(0, Math.min(100, pct + 1)) / 100)),
    onTheme: applyTheme,
    zoom(dir) {
      font = dir === 0 ? 108 : Math.max(60, Math.min(220, font + dir * 10));
      rendition.themes.fontSize(`${font}%`);
      zoomLabel(font / 100);
    },
  };
  zoomLabel(font / 100);
  setupDock({ pages: true });

  const meta = await book.loaded.metadata;
  chip([meta.title, meta.creator].filter(Boolean).join(" · "));
  setTimeout(() => chip(""), 4000);
  const nav = await book.loaded.navigation;
  const items = [];
  const walk = (list, depth) => list.forEach((t) => { items.push({ title: t.label.trim(), depth, go: () => rendition.display(t.href) }); walk(t.subitems || [], depth + 1); });
  walk(nav.toc, 0);
  setToc(items);
  book.locations.generate(1600).then(() => {
    const loc = rendition.currentLocation();
    if (loc?.start) $("page-input").value = Math.round(book.locations.percentageFromCfi(loc.start.cfi) * 100);
    $("page-total").textContent = "%";
  });
}

/* ---------------- slides without LibreOffice ---------------- */

async function renderPptx() {
  await loadScript("pptx-preview.js");
  const host = el("div", "slides-host");
  const inner = el("div");
  host.append(inner);
  view.replaceChildren(host);
  view.prepend($("loading") || "");
  const width = Math.min(1280, view.clientWidth - 48);
  const previewer = pptxPreview.init(inner, { width, height: Math.round(width * 9 / 16), mode: "list" });
  await previewer.preview(await fetchBuffer());
  setLoading(false);
  ctl = { zoom: (d) => defaultZoom(d, host) };
  setupDock({});
  chip("Approximate layout. Install LibreOffice for exact slides.");
  setTimeout(() => chip(""), 6000);
}

/* ---------------- fonts, media, archives, hex ---------------- */

async function renderFont() {
  const face = new FontFace("LixPreview", `url(${DOC_URL})`);
  await face.load();
  document.fonts.add(face);
  const box = el("div", "font-sample");
  const sample = "The quick brown fox jumps over the lazy dog";
  box.innerHTML = `<h1>${esc(doc.name.replace(/\.[^.]+$/, ""))}</h1><div class="meta">${esc(doc.ext.toUpperCase())} font · ${humanSize(doc.size)}</div>`;
  for (const px of [72, 48, 32, 22, 16]) {
    const r = el("div", "row");
    r.style.cssText = `font-family: LixPreview; font-size: ${px}px`;
    r.textContent = px === 72 ? "Aa Bb Cc 123" : sample;
    box.append(r);
  }
  const g = el("div", "glyphs");
  g.style.fontFamily = "LixPreview";
  g.textContent = "ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz 0123456789 !?&@#%(){}[]";
  box.append(g);
  setLoading(false);
  view.replaceChildren(box);
}

const AUDIO = new Set(["mp3", "ogg", "oga", "opus", "wav", "flac", "m4a", "aac", "wma", "aiff", "aif", "mka", "weba", "mid", "midi"]);
const SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 3];
const ICON = {
  play: '<path class="fill" d="M5 3.2v9.6L13 8z"/>',
  pause: '<path d="M5.5 3.5v9M10.5 3.5v9" stroke-width="2.2"/>',
  prev: '<path d="M3.5 3.5v9"/><path class="fill" d="M13 3.5v9L5.5 8z"/>',
  next: '<path d="M12.5 3.5v9"/><path class="fill" d="M3 3.5v9L10.5 8z"/>',
  vol: '<path class="fill" d="M2.5 6h2.5l3.5-3v10L5 10H2.5z"/><path d="M11 5.5a3.5 3.5 0 0 1 0 5M12.8 3.6a6 6 0 0 1 0 8.8"/>',
  mute: '<path class="fill" d="M2.5 6h2.5l3.5-3v10L5 10H2.5z"/><path d="m11 6 3.5 4M14.5 6 11 10"/>',
  cc: '<rect x="1.8" y="3.3" width="12.4" height="9.4" rx="2"/><path d="M7 6.6a1.8 1.8 0 1 0 0 2.8M11.6 6.6a1.8 1.8 0 1 0 0 2.8"/>',
  audio: '<path d="M6 12.5V3.8l7-1.5v8.7"/><circle cx="4.3" cy="12.5" r="1.8"/><circle cx="11.3" cy="11" r="1.8"/>',
  loop: '<path d="M3 7V6a2 2 0 0 1 2-2h8l-2-2M13 9v1a2 2 0 0 1-2 2H3l2 2"/>',
  pip: '<rect x="1.5" y="2.5" width="13" height="11" rx="1.6"/><rect class="fill" x="8" y="8" width="5" height="4" rx=".8"/>',
  full: '<path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"/>',
  back: '<path d="M6.5 3.5 2 8l4.5 4.5M2.5 8h11.5"/>',
  close: '<path d="m4 4 8 8M12 4l-8 8"/>',
  restore: '<rect x="1.5" y="2.5" width="13" height="11" rx="1.6"/><path d="M5 10.5 9.5 6M5.5 6h4v4"/>',
};
const icon = (name) => `<svg viewBox="0 0 16 16">${ICON[name]}</svg>`;
const fmtTime = (t) => {
  if (!isFinite(t)) return "--:--";
  t = Math.max(0, Math.floor(t));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = String(t % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
};
function post(msg) {
  window.webkit?.messageHandlers?.lix?.postMessage(JSON.stringify(msg));
}
function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {}
  return null;
}

async function renderMedia() {
  const audio = AUDIO.has(doc.ext);
  const pip = !!q.get("pip");
  const m = document.createElement(audio ? "audio" : "video");
  m.preload = "auto";
  m.autoplay = true;
  // GStreamer can't read lix:// URLs; the app streams media over loopback HTTP instead.
  // CORS mode lets Web Audio read it, which the volume boost past 100% needs.
  if (q.get("media")) m.crossOrigin = "anonymous";
  m.src = q.get("media") || DOC_URL;

  const p = el("div", `player${audio ? " audio" : ""}${pip ? " pip" : ""}`);
  const btn = (name, title, cls = "") => `<button class="icon ${cls}" data-act="${name}" title="${title}">${icon(name)}</button>`;
  // Picture-in-picture is just play, a progress bar, back and close, like a browser's.
  p.innerHTML = pip ? `
    <div class="subs" aria-live="off"></div>
    <div class="osd" hidden></div>
    <div class="pip-top"><button class="icon" data-act="back" title="Back to the main window">${icon("restore")}</button><span class="grow"></span>${btn("close", "Close")}</div>
    <div class="pip-center">${btn("play", "Play (Space)", "big")}</div>
    <div class="bar">
      <div class="seek"><div class="buffered"></div><input type="range" min="0" max="1000" value="0" step="1" aria-label="Seek"><div class="hover-time" hidden></div></div>
      <span class="time" hidden></span><input class="volume" type="range" min="0" max="2" step="0.02" value="1" hidden>
    </div>
    <div class="menu" hidden></div><div class="pip-note" hidden></div>` : `
    ${audio ? `<div class="art"><div class="disc">♪</div><div class="track-name">${esc(doc.name.replace(/\.[^.]+$/, ""))}</div><div class="track-meta">${esc(doc.ext.toUpperCase())} · ${humanSize(doc.size)}</div></div>` : ""}
    <div class="subs" aria-live="off"></div>
    <div class="osd" hidden></div>
    <div class="pip-note" hidden><p>Playing in picture-in-picture</p><button class="pill" data-act="return">Bring it back</button></div>
    <div class="bar">
      <div class="seek"><div class="buffered"></div><input type="range" min="0" max="1000" value="0" step="1" aria-label="Seek"><div class="hover-time" hidden></div></div>
      <div class="row">
        ${btn("prev", "Previous file in folder (PgUp)")}
        ${btn("play", "Play (Space)", "big")}
        ${btn("next", "Next file in folder (PgDn)")}
        ${btn("vol", "Mute (M)")}<input class="volume" type="range" min="0" max="2" step="0.02" value="1" aria-label="Volume" title="Volume (up to 200%)">
        <span class="time">0:00 / --:--</span>
        <span class="grow"></span>
        <button class="label speed" data-act="speed" title="Playback speed ([ and ])">1×</button>
        ${audio ? "" : btn("cc", "Subtitles (C)")}
        ${btn("audio", "Audio track (A)", "")}
        ${btn("loop", "Repeat (L)")}
        ${audio ? "" : btn("pip", "Picture in picture (P)")}
        ${btn("full", "Fullscreen (F)")}
      </div>
    </div>
    <div class="menu" hidden></div>`;
  p.prepend(m);
  const $p = (sel) => p.querySelector(sel);
  const seek = $p(".seek input"), vol = $p(".volume"), time = $p(".time"), menu = $p(".menu"), osd = $p(".osd");
  const act = (name) => $p(`[data-act="${name}"]`) || el("button"); // missing in compact layouts
  act("audio").hidden = true;
  setLoading(false);
  view.replaceChildren(p);
  view.classList.add("media-mode");

  // ---- state shown in the bar ----
  const posKey = `lixpos:${doc.name}:${doc.size}`;
  let osdTimer, idleT, saveT = 0, scrubbing = false;
  function flash(text) {
    osd.textContent = text;
    osd.hidden = false;
    clearTimeout(osdTimer);
    osdTimer = setTimeout(() => (osd.hidden = true), 900);
  }
  function syncPlay() {
    act("play").innerHTML = icon(m.paused ? "play" : "pause");
    act("play").title = m.paused ? "Play (Space)" : "Pause (Space)";
    p.classList.toggle("paused", m.paused);
    wake();
  }
  function syncTime() {
    if (!scrubbing && m.duration) seek.value = (m.currentTime / m.duration) * 1000;
    time.textContent = `${fmtTime(m.currentTime)} / ${fmtTime(m.duration)}`;
    seek.style.setProperty("--played", `${m.duration ? (m.currentTime / m.duration) * 100 : 0}%`);
    const b = m.buffered;
    let end = 0;
    for (let k = 0; k < b.length; k++) if (b.start(k) <= m.currentTime + 1) end = Math.max(end, b.end(k));
    $p(".buffered").style.width = `${m.duration ? (end / m.duration) * 100 : 0}%`;
    const now = Date.now();
    if (now - saveT > 3000 && m.duration > 120) {
      saveT = now;
      store(posKey, m.currentTime > 10 && m.currentTime < m.duration - 20 ? String(m.currentTime) : null);
    }
    if (pip) post({ cmd: "pip-time", t: m.currentTime });
  }
  // Volume runs 0–200%. The element handles it until you first go past 100%; then a Web Audio
  // gain node takes over the whole range, since WebKit stops applying the element's own
  // volume (and mute) once its sound is routed through Web Audio.
  let level = 1, boost = null;
  function setLevel(v) {
    level = Math.min(2, Math.max(0, Math.round(v * 100) / 100));
    if (level > 1 && !boost) {
      try {
        const ctx = new AudioContext();
        const gain = ctx.createGain();
        ctx.createMediaElementSource(m).connect(gain).connect(ctx.destination);
        boost = { ctx, gain };
      } catch (err) {
        console.error(err);
        level = 1;
      }
    }
    if (boost) {
      m.volume = 1;
      boost.gain.gain.value = m.muted ? 0 : level;
      if (boost.ctx.state === "suspended") boost.ctx.resume();
    } else {
      m.volume = Math.min(1, level);
    }
    syncVol();
  }
  function syncVol() {
    const v = m.muted ? 0 : level;
    act("vol").innerHTML = icon(v === 0 ? "mute" : "vol");
    vol.value = v;
    vol.style.setProperty("--level", `${v * 50}%`);
    vol.classList.toggle("boost", v > 1);
    store("lixvol", String(level));
  }
  function wake() {
    p.classList.remove("idle");
    clearTimeout(idleT);
    if (!m.paused && !audio) idleT = setTimeout(() => { if (menu.hidden) p.classList.add("idle"); }, 2500);
  }
  const setSpeed = (r) => {
    m.playbackRate = r;
    $p(".speed") && ($p(".speed").textContent = `${r}×`);
    flash(`${r}×`);
  };
  const stepSpeed = (d) => setSpeed(SPEEDS[Math.min(SPEEDS.length - 1, Math.max(0, SPEEDS.indexOf(m.playbackRate) + d))] || 1);
  const skip = (s) => { m.currentTime = Math.min(m.duration || 0, Math.max(0, m.currentTime + s)); flash(`${s > 0 ? "+" : "−"}${Math.abs(s)} s`); };
  const toggle = () => (m.paused ? m.play() : m.pause());
  const setVolume = (v) => { m.muted = false; setLevel(v); flash(`Volume ${Math.round(level * 100)}%`); };

  const savedVol = parseFloat(store("lixvol") ?? "1");
  setLevel(Number.isFinite(savedVol) ? savedVol : 1);
  for (const ev of ["play", "pause"]) m.addEventListener(ev, syncPlay);
  m.addEventListener("timeupdate", syncTime);
  m.addEventListener("progress", syncTime);
  m.addEventListener("volumechange", () => { if (boost) boost.gain.gain.value = m.muted ? 0 : level; syncVol(); });
  m.addEventListener("loadedmetadata", () => {
    const start = pip ? parseFloat(q.get("t")) : parseFloat(store(posKey) ?? "");
    if (start > 0 && start < m.duration - 5) {
      m.currentTime = start;
      if (!pip) chip(`Resumed at ${fmtTime(start)} · press 0 to start over`), setTimeout(() => chip(""), 4000);
    }
    m.play().catch(() => {});
    if (pip) m.addEventListener("canplay", () => m.paused && m.play().catch(() => {}), { once: true });
    syncTime();
    if (m.audioTracks?.length > 1) act("audio").hidden = false;
    if (!audio && !m.videoWidth) p.classList.add("audio");
    if (pip && m.videoWidth) post({ cmd: "pip-size", w: m.videoWidth, h: m.videoHeight });
  });
  m.addEventListener("ended", () => {
    store(posKey, null);
    if (!m.loop && !pip) post({ cmd: "step", dir: 1, kind: "media" });
  });
  m.addEventListener("error", () => showMessage("Can't play this file", "This format or codec isn't supported by GStreamer on this system. Installing <code>gstreamer1.0-libav</code> and <code>gstreamer1.0-plugins-bad</code> adds most common codecs."));

  // ---- seeking ----
  seek.addEventListener("input", () => {
    scrubbing = true;
    if (m.duration) time.textContent = `${fmtTime((seek.value / 1000) * m.duration)} / ${fmtTime(m.duration)}`;
  });
  seek.addEventListener("change", () => { scrubbing = false; if (m.duration) m.currentTime = (seek.value / 1000) * m.duration; });
  seek.addEventListener("mousemove", (e) => {
    const r = seek.getBoundingClientRect(), tip = $p(".hover-time");
    if (!m.duration) return;
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    tip.textContent = fmtTime(f * m.duration);
    tip.style.left = `${f * 100}%`;
    tip.hidden = false;
  });
  seek.addEventListener("mouseleave", () => ($p(".hover-time").hidden = true));
  vol.addEventListener("input", () => { m.muted = false; setLevel(parseFloat(vol.value)); if (level > 1) flash(`Volume ${Math.round(level * 100)}%`); });

  // ---- menus: subtitles, audio tracks, speed ----
  let subs = null, subLoading = null;
  function openMenu(title, items, anchor) {
    menu.innerHTML = `<header>${esc(title)}</header>`;
    for (const it of items) {
      if (it.header) { menu.append(Object.assign(el("header"), { textContent: it.header })); continue; }
      const b = el("button", it.on ? "on" : "");
      b.textContent = it.label;
      b.onclick = () => { if (!it.keep) closeMenu(); it.pick(); }; // `keep` items, like timing steps, leave it open
      menu.append(b);
    }
    const r = anchor.getBoundingClientRect(), pr = p.getBoundingClientRect();
    menu.style.right = `${Math.max(8, pr.right - r.right)}px`;
    menu.hidden = false;
    wake();
  }
  const closeMenu = () => (menu.hidden = true);
  async function loadSubs() {
    subs ||= await (await fetchOk(`../subs/${doc.id}`)).json().catch(() => []);
    return subs;
  }
  // Cues are drawn in our own layer so they can sit above the control bar.
  const subLayer = $p(".subs");
  // `byTime` matches cues to the clock: right after a timing change WebKit's activeCues are stale.
  function drawCues(byTime = false) {
    subLayer.replaceChildren();
    const now = m.currentTime;
    for (const t of m.textTracks) {
      if (t.mode !== "hidden" || !t.cues) continue;
      for (const cue of byTime === true ? t.cues : t.activeCues || []) {
        if (byTime === true && (cue.startTime > now || cue.endTime <= now)) continue;
        const line = el("div", "cue");
        line.append(cue.getCueAsHTML());
        subLayer.append(line);
      }
    }
  }

  // Subtitle timing: every cue moves by `subDelay` seconds (positive = later). Remembered per file.
  const delayKey = `lixsubdelay:${doc.name}:${doc.size}`;
  let subDelay = parseFloat(store(delayKey) ?? "0") || 0;
  function shiftCues(t) {
    for (const c of t.cues || []) {
      c.lixStart ??= c.startTime;
      c.lixEnd ??= c.endTime;
      const start = Math.max(0, c.lixStart + subDelay), end = Math.max(0, c.lixEnd + subDelay);
      // Move the edge in the direction of travel first so start never passes end.
      if (start > c.startTime) { c.endTime = end; c.startTime = start; } else { c.startTime = start; c.endTime = end; }
    }
  }
  const showingTrack = () => [...p.querySelectorAll("track")].find((t) => t.track.mode === "hidden");
  function setDelay(d) {
    if (!showingTrack()) { flash("Turn subtitles on first (C)"); return; }
    subDelay = Math.round(d * 10) / 10;
    store(delayKey, subDelay ? String(subDelay) : null);
    for (const tr of p.querySelectorAll("track")) shiftCues(tr.track);
    drawCues(true);
    flash(subDelay ? `Subtitles ${subDelay > 0 ? "later" : "earlier"} by ${Math.abs(subDelay).toFixed(1)} s` : "Subtitle timing reset");
  }
  const delayLabel = () => (subDelay ? `${subDelay > 0 ? "+" : "−"}${Math.abs(subDelay).toFixed(1)} s` : "in sync");
  function showSub(s) {
    for (const t of m.textTracks) { t.mode = "disabled"; t.oncuechange = null; }
    subLayer.replaceChildren();
    store("lixsublang", s ? s.lang || s.label : "off");
    if (!s) { flash("Subtitles off"); return; }
    let tr = p.querySelector(`track[data-key="${s.key}"]`);
    if (!tr) {
      tr = Object.assign(document.createElement("track"), { kind: "subtitles", label: s.label, srclang: s.lang || "", src: s.url || `../sub/${doc.id}/${s.key}` });
      tr.dataset.key = s.key;
      subLoading = s.key;
      chip(`Loading subtitles: ${s.label}…`);
      tr.addEventListener("load", () => { shiftCues(tr.track); drawCues(true); if (subLoading === s.key) chip(""); });
      tr.addEventListener("error", () => chip("Couldn't load these subtitles"));
      m.append(tr);
    }
    tr.track.mode = "hidden";
    tr.track.oncuechange = drawCues;
    act("cc").classList.add("on");
    flash(s.label);
  }
  async function subMenu() {
    const list = await loadSubs();
    const showing = showingTrack()?.dataset.key;
    const step = (d) => ({ keep: true, pick: () => { setDelay(subDelay + d); subMenu(); } });
    openMenu("Subtitles", [
      { label: "Off", on: !showing, pick: () => { showSub(null); act("cc").classList.remove("on"); } },
      ...list.map((s) => ({ label: s.label, on: showing === s.key, pick: () => showSub(s) })),
      { label: "Load subtitle file…", pick: () => post({ cmd: "pick-sub" }) },
      ...(showing ? [
        { header: `Timing · ${delayLabel()}` },
        { label: "Show earlier  (Z)", ...step(-0.1) },
        { label: "Show later  (X)", ...step(0.1) },
        ...(subDelay ? [{ label: "Reset timing", keep: true, pick: () => { setDelay(0); subMenu(); } }] : []),
      ] : []),
    ], act("cc"));
  }
  // A file picked in the dialog or dropped on the window.
  window.lix.addSubFile = async (s) => {
    const list = await loadSubs();
    if (!list.some((x) => x.key === s.key)) list.push(s);
    showSub(s);
  };
  async function cycleSubs() {
    const list = await loadSubs();
    if (!list.length) { flash("No subtitles found · open the CC menu to load a file"); return; }
    const showing = [...p.querySelectorAll("track")].findIndex((t) => t.track.mode === "hidden");
    const keys = [...p.querySelectorAll("track")].map((t) => t.dataset.key);
    const cur = showing < 0 ? -1 : list.findIndex((s) => s.key === keys[showing]);
    const next = list[cur + 1];
    if (next) showSub(next); else { showSub(null); act("cc").classList.remove("on"); }
  }
  function audioMenu() {
    const tracks = [...(m.audioTracks || [])];
    openMenu("Audio track", tracks.map((t, k) => ({
      label: [t.label, t.language].filter(Boolean).join(" · ") || `Track ${k + 1}`,
      on: t.enabled,
      pick: () => tracks.forEach((x) => (x.enabled = x === t)),
    })), act("audio"));
  }
  function speedMenu() {
    openMenu("Speed", SPEEDS.map((r) => ({ label: r === 1 ? "Normal" : `${r}×`, on: m.playbackRate === r, pick: () => setSpeed(r) })), $p(".speed"));
  }
  if (!audio && !pip) {
    // Bring back the last subtitle language the user picked.
    const want = store("lixsublang");
    if (want && want !== "off") loadSubs().then((list) => { const s = list.find((x) => (x.lang || x.label) === want); if (s) showSub(s); });
  }

  function enterPip() {
    m.pause();
    p.classList.add("in-pip");
    $p(".pip-note").hidden = false;
    post({ cmd: "pip", t: m.currentTime });
  }
  const actions = {
    play: toggle, prev: () => post({ cmd: "step", dir: -1, kind: "media" }), next: () => post({ cmd: "step", dir: 1, kind: "media" }),
    vol: () => (m.muted = !m.muted), speed: speedMenu, cc: subMenu, audio: audioMenu,
    loop: () => { m.loop = !m.loop; act("loop").classList.toggle("on", m.loop); flash(m.loop ? "Repeat on" : "Repeat off"); },
    pip: enterPip, back: () => post({ cmd: "pip-return" }), return: () => post({ cmd: "pip-return" }),
    close: () => post({ cmd: "pip-close" }), full: () => toggleFullscreen(p),
  };
  p.addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]");
    if (b) { e.stopPropagation(); actions[b.dataset.act]?.(); return; }
    if (!menu.contains(e.target)) closeMenu();
    if (!pip && (e.target === m || e.target.classList.contains("art") || e.target === p)) toggle();
  });
  if (pip) {
    // The window has no frame: dragging the video moves it, dragging an edge resizes it.
    const edgeAt = (e) => {
      const B = 10;
      return (e.clientY < B ? "n" : e.clientY > innerHeight - B ? "s" : "") + (e.clientX < B ? "w" : e.clientX > innerWidth - B ? "e" : "");
    };
    const CURSOR = { n: "ns-resize", s: "ns-resize", e: "ew-resize", w: "ew-resize", ne: "nesw-resize", sw: "nesw-resize", nw: "nwse-resize", se: "nwse-resize" };
    p.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest("button, input")) return;
      const edge = edgeAt(e);
      post(edge ? { cmd: "pip-resize", edge } : { cmd: "pip-drag" });
    });
    p.addEventListener("mousemove", (e) => { p.style.cursor = CURSOR[edgeAt(e)] || ""; }, { passive: true });
    p.addEventListener("mouseleave", () => { clearTimeout(idleT); p.classList.add("idle"); });
    addEventListener("resize", () => post({ cmd: "pip-resized" })); // the app snaps the window to the video's shape
  } else {
    m.addEventListener("dblclick", () => toggleFullscreen(p));
  }
  p.addEventListener("mousemove", wake, { passive: true });
  p.addEventListener("wheel", (e) => { if (!e.ctrlKey && !menu.contains(e.target)) { e.preventDefault(); setVolume(level + (e.deltaY < 0 ? 0.05 : -0.05)); } }, { passive: false });

  ctl = {
    noFind: true,
    zoom(dir) { if (dir === 0) setSpeed(1); else stepSpeed(dir); },
    key(e) {
      const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const map = {
        " ": toggle, k: toggle, ArrowRight: () => skip(e.shiftKey ? 30 : 5), ArrowLeft: () => skip(e.shiftKey ? -30 : -5),
        l: () => skip(10), j: () => skip(-10), ArrowUp: () => setVolume(level + 0.05), ArrowDown: () => setVolume(level - 0.05),
        m: () => (m.muted = !m.muted), f: actions.full, c: audio ? null : cycleSubs, p: audio || pip ? null : enterPip,
        "[": () => stepSpeed(-1), "]": () => stepSpeed(1), "\\": () => setSpeed(1), 0: () => (m.currentTime = 0),
        PageDown: actions.next, PageUp: actions.prev, ",": () => m.paused && (m.currentTime -= 1 / 24), ".": () => m.paused && (m.currentTime += 1 / 24),
        z: audio ? null : () => setDelay(subDelay - (e.shiftKey ? 1 : 0.1)), x: audio ? null : () => setDelay(subDelay + (e.shiftKey ? 1 : 0.1)),
        Escape: closeMenu,
      };
      if (/^[1-9]$/.test(k) && m.duration) map[k] = () => (m.currentTime = (m.duration * Number(k)) / 10);
      const f = map[k];
      if (!f) return false;
      f();
      wake();
      return true;
    },
  };
  window.lix.pipClosed = (t, play = true) => {
    p.classList.remove("in-pip");
    $p(".pip-note").hidden = true;
    if (t > 0) m.currentTime = t;
    if (play) m.play();
  };
  syncPlay();
  syncVol();
  view.focus();
}

async function renderArchive() {
  const entries = await (await fetchOk(`../list/${doc.id}`)).json();
  const files = entries.filter((e) => !e.dir);
  const total = files.reduce((s, e) => s + (e.size || 0), 0);
  const rows = entries.slice(0, 20000).map((e) => `<tr class="${e.dir ? "dir" : ""}"><td class="nm">${esc(e.name)}</td><td class="sz">${e.dir ? "" : humanSize(e.size)}</td></tr>`);
  const box = el("div", "listing", `<h2>${files.length.toLocaleString()} files · ${humanSize(total)} uncompressed · ${humanSize(doc.size)} on disk</h2><table>${rows.join("")}</table>`);
  setLoading(false);
  view.replaceChildren(box);
}

async function renderHex() {
  const bytes = new Uint8Array(await fetchBuffer(`../head/${doc.id}?n=65536`));
  const lines = [];
  for (let o = 0; o < bytes.length; o += 16) {
    const row = bytes.subarray(o, o + 16);
    const hex = Array.from(row, (b) => b.toString(16).padStart(2, "0")).join(" ").padEnd(47);
    const ascii = Array.from(row, (b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : "·")).join("");
    lines.push(`<span class="o">${o.toString(16).padStart(8, "0")}</span>  ${hex.slice(0, 23)}  ${hex.slice(24)}  <span class="a">${esc(ascii)}</span>`);
  }
  const box = el("div", "hex");
  box.innerHTML = lines.join("\n");
  setLoading(false);
  view.replaceChildren(
    el("div", "note", `No viewer for this file type. Showing raw bytes${doc.size > 65536 ? ` (first 64 KB of ${humanSize(doc.size)})` : ""}.`),
    box,
  );
}

/* ---------------- dispatch ---------------- */

const SLIDE_EXTS = new Set(["pptx", "pptm", "ppsx", "potx", "ppt", "pps", "odp", "key"]);
const renderers = {
  pdf: () => renderPdf(DOC_URL),
  office: () => { setLoading("Converting with LibreOffice…"); return renderPdf(`../pdf/${doc.id}`, { slides: SLIDE_EXTS.has(doc.ext) }); },
  pptx: renderPptx,
  nooffice: () => showMessage("LibreOffice needed", `Lix View uses LibreOffice to show <b>.${esc(doc.ext)}</b> files exactly as they look. Install it with:<br><br><code>sudo apt install libreoffice-writer-nogui libreoffice-impress-nogui</code>`),
  epub: renderEpub,
  markdown: renderMarkdown,
  docx: renderDocx,
  sheet: renderSheet,
  psd: renderPsd,
  image: () => renderImage(DOC_URL),
  rawimage: () => renderImage(`../png/${doc.id}`),
  html: renderHtml,
  json: renderJson,
  code: renderCode,
  archive: renderArchive,
  font: renderFont,
  media: renderMedia,
  hex: renderHex,
};

(async () => {
  try {
    await (renderers[doc.kind] || renderHex)();
  } catch (err) {
    console.error(err);
    if (doc.ext === "ai") showMessage("Can't show this Illustrator file", "Only Illustrator files saved with PDF compatibility (the default since CS) can be previewed.");
    else showMessage("Couldn't open this file", esc(err?.message || err));
  }
  view.focus();
})();
