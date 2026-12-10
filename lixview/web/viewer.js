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
  if (text) window.find(text, false, back, true, false, false, false);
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
  if (e.target.tagName === "INPUT") return;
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

async function markdownToHtml(md) {
  await Promise.all([loadScript("marked.js"), loadScript("purify.js"), loadScript("highlight.js")]);
  const html = marked.parse(md, { gfm: true, breaks: false });
  return DOMPurify.sanitize(html, { USE_PROFILES: { html: true }, FORBID_TAGS: ["style", "form"], FORBID_ATTR: ["style"] });
}
function polishProse(host) {
  for (const code of host.querySelectorAll("pre code")) {
    const m = code.className.match(/language-([\w+-]+)/);
    if (m && hljs.getLanguage(m[1])) code.innerHTML = hljs.highlight(code.textContent, { language: m[1] }).value;
    else if (code.textContent.length < 20000) code.innerHTML = hljs.highlightAuto(code.textContent).value;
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

const BIG_TEXT = 4 * 1024 * 1024;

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

async function renderCode() {
  const big = doc.size > BIG_TEXT;
  let text = await fetchText(big ? `../head/${doc.id}?n=${BIG_TEXT}` : DOC_URL);
  const lang = langFor(doc.ext, doc.name);
  const prose = !lang && ["txt", "text", "nfo", "me", ""].includes(doc.ext) && !big;
  setLoading(false);
  if (prose) {
    const a = el("article", "prose plain");
    a.textContent = text;
    view.replaceChildren(a);
    return;
  }
  let html = esc(text);
  if (lang && text.length < 1_500_000) {
    await loadScript("highlight.js");
    if (hljs.getLanguage(lang)) html = hljs.highlight(text, { language: lang, ignoreIllegals: true }).value;
  }
  const lines = splitHighlighted(html);
  if (lines.length > 1 && lines.at(-1) === "") lines.pop();
  const box = el("div", "code" + (doc.ext === "log" ? " wrap" : ""));
  box.innerHTML = lines.map((l) => `<span class="ln">${l || " "}</span>`).join("");
  const parts = [box];
  if (big) parts.unshift(el("div", "note", `Large file: showing the first ${humanSize(BIG_TEXT)} of ${humanSize(doc.size)}.`));
  view.replaceChildren(...parts);
  chip(`${lines.length.toLocaleString()} lines${lang ? ` · ${lang}` : ""}`);
}

async function renderJson() {
  if (doc.ext === "ipynb") return renderNotebook();
  const text = await fetchText();
  let pretty = text;
  try { pretty = JSON.stringify(JSON.parse(text), null, 2); } catch { /* show as-is */ }
  await loadScript("highlight.js");
  const lines = splitHighlighted(pretty.length < 1_500_000 ? hljs.highlight(pretty, { language: "json" }).value : esc(pretty));
  const box = el("div", "code");
  box.innerHTML = lines.map((l) => `<span class="ln">${l || " "}</span>`).join("");
  setLoading(false);
  view.replaceChildren(box);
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

const MAX_ROWS = 5000, MAX_COLS = 300;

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
    const skip = new Set();
    const span = {};
    for (const m of ws["!merges"] || []) {
      span[`${m.s.r},${m.s.c}`] = [m.e.r - m.s.r + 1, m.e.c - m.s.c + 1];
      for (let y = m.s.r; y <= m.e.r; y++) for (let x = m.s.c; x <= m.e.c; x++) if (y !== m.s.r || x !== m.s.c) skip.add(`${y},${x}`);
    }
    const cols = ws["!cols"] || [];
    let h = "<table class=grid><thead><tr><th class=rh></th>";
    for (let c = r.s.c; c <= lastC; c++) {
      const w = cols[c]?.wpx;
      h += `<th${w ? ` style="min-width:${Math.round(w)}px"` : ""}>${XLSX.utils.encode_col(c)}</th>`;
    }
    h += "</tr></thead><tbody>";
    for (let y = r.s.r; y <= lastR; y++) {
      h += `<tr><th class=rh>${y + 1}</th>`;
      for (let x = r.s.c; x <= lastC; x++) {
        const k = `${y},${x}`;
        if (skip.has(k)) continue;
        const cell = ws[XLSX.utils.encode_cell({ r: y, c: x })];
        const sp = span[k];
        const attrs = (sp ? ` rowspan=${sp[0]} colspan=${sp[1]}` : "") + (cell?.t === "n" ? " class=num" : "");
        let text = cell ? (cell.w ?? (cell.v instanceof Date ? cell.v.toLocaleDateString() : cell.v ?? "")) : "";
        if (text === "" && cell?.f) text = `=${cell.f}`; // formula saved without a cached result
        h += `<td${attrs}${cell?.f ? ` title="=${esc(cell.f)}"` : ""}>${esc(text)}</td>`;
      }
      h += "</tr>";
    }
    wrap.innerHTML = h + "</tbody></table>";
    wrap.scrollTop = wrap.scrollLeft = 0;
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
  s.append(node);
  node.addEventListener("click", () => s.classList.toggle("actual"));
  if (w && h && w <= 64 && h <= 64) s.classList.add("pixel");
  chip(w && h ? `${w} × ${h} px · ${humanSize(doc.size)}` : humanSize(doc.size));
  setLoading(false);
  view.replaceChildren(s);
  ctl = {
    zoom(dir) {
      if (dir === 0) { s.classList.remove("actual"); node.style.width = ""; zoomLabel(1); return; }
      s.classList.add("actual");
      const cur = node.getBoundingClientRect().width;
      const next = Math.max(16, cur * (dir > 0 ? 1.2 : 1 / 1.2));
      node.style.width = `${next}px`;
      if (w) zoomLabel(next / w);
    },
  };
  setupDock({ zoom: true });
}

async function renderImage(src) {
  const img = new Image();
  img.decoding = "async";
  img.alt = doc.name;
  img.src = src;
  try {
    await img.decode();
  } catch {
    throw new Error("This image could not be decoded");
  }
  stage(img, { w: img.naturalWidth, h: img.naturalHeight });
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
async function renderMedia() {
  const audio = AUDIO.has(doc.ext);
  const m = document.createElement(audio ? "audio" : "video");
  m.controls = true;
  m.preload = "metadata";
  // GStreamer can't read lix:// URLs; the app streams media over loopback HTTP instead.
  m.src = q.get("media") || DOC_URL;
  const box = el("div", audio ? "media audio-card" : "media");
  if (audio) box.append(el("div", "audio-art", "♪"), el("div", "audio-name", esc(doc.name)));
  box.append(m);
  setLoading(false);
  view.replaceChildren(box);
  m.addEventListener("error", () => showMessage("Can't play this file", "This format or codec isn't supported by GStreamer on this system. Installing <code>gstreamer1.0-libav</code> and <code>gstreamer1.0-plugins-bad</code> adds most common codecs."));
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
