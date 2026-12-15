"""Lix View: a small, all-in-one document viewer for Linux.

The window is GTK4 + libadwaita. Documents are rendered inside a WebKit view
by the bundled web viewer (web/). Python serves the viewer and the opened
document through the private ``lix://`` URI scheme, and does the few jobs a
browser can't: LibreOffice conversion, exotic image decoding and archive
listings.
"""

import hashlib
import http.server
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango, WebKit  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import media  # noqa: E402

# WebKit's GL video sink can't upload 10-bit frames (HEVC Main 10, common in MKVs) on
# some drivers and stops playback; the software sink handles every format.
os.environ.setdefault("WEBKIT_GST_DISABLE_GL_SINK", "1")

APP_ID = "io.github.lixview.LixView"
VERSION = "1.4.0"
DEVELOPER = "LixTools"
PATREON_URL = "https://patreon.com/cw/LixTools"
WEB_DIR = Path(__file__).resolve().parent / "web"
CONFIG_FILE = Path(GLib.get_user_config_dir()) / "lixview" / "settings.json"
CACHE_DIR = Path(GLib.get_user_cache_dir()) / "lixview"
RECENT_MAX = 40

# extension -> viewer kind. Anything not listed is sniffed (text / media / hex).
KINDS = {
    "pdf": "pdf",
    "ai": "pdf",
    "epub": "epub",
    "md": "markdown", "markdown": "markdown", "mdown": "markdown", "mkd": "markdown",
    "docx": "docx", "docm": "docx", "dotx": "docx", "dotm": "docx",
    "xlsx": "sheet", "xlsm": "sheet", "xlsb": "sheet", "xls": "sheet", "xltx": "sheet",
    "ods": "sheet", "fods": "sheet", "csv": "sheet", "tsv": "sheet", "numbers": "sheet",
    "pptx": "office", "pptm": "office", "ppsx": "office", "potx": "office",
    "ppt": "office", "pps": "office", "odp": "office", "key": "office",
    "doc": "office", "dot": "office", "odt": "office", "rtf": "office",
    "wpd": "office", "pages": "office", "vsdx": "office", "vsd": "office", "odg": "office",
    "psd": "psd", "psb": "psd",
    "html": "html", "htm": "html", "xhtml": "html",
    "json": "json", "geojson": "json", "ipynb": "json",
    "zip": "archive", "jar": "archive", "apk": "archive", "whl": "archive", "cbz": "archive",
    "tar": "archive", "gz": "archive", "tgz": "archive", "bz2": "archive", "xz": "archive",
    "txz": "archive", "tbz2": "archive",
    "ttf": "font", "otf": "font", "woff": "font", "woff2": "font",
}
# Images WebKit draws itself; other image types are converted to PNG here.
WEB_IMAGES = {"png", "jpg", "jpeg", "jfif", "pjpeg", "gif", "webp", "svg", "bmp", "ico",
              "avif", "apng", "cur"}
OTHER_IMAGES = {"tif", "tiff", "heic", "heif", "tga", "pnm", "ppm", "pgm", "pbm", "jxl",
                "jp2", "j2k", "qoi", "xbm", "xpm", "icns", "dds", "exr", "hdr"}
AUDIO = {"mp3", "ogg", "oga", "opus", "wav", "flac", "m4a", "aac", "wma", "aiff", "aif", "mka", "weba", "mid", "midi"}
VIDEO = {"mp4", "m4v", "mkv", "webm", "mov", "avi", "ogv", "wmv", "flv", "3gp", "mpg", "mpeg", "ts", "mts", "m2ts"}
# Office kinds that have an in-browser renderer when LibreOffice is missing.
OFFICE_FALLBACK = {"pptx", "ppsx", "pptm", "potx"}

MIME = {
    ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
    ".css": "text/css", ".json": "application/json", ".wasm": "application/wasm",
    ".svg": "image/svg+xml", ".png": "image/png", ".bcmap": "application/octet-stream",
    ".pfb": "application/octet-stream", ".ttf": "font/ttf", ".icc": "application/octet-stream",
}


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def time_ago(t):
    d = time.time() - t
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 7 * 86400:
        return f"{int(d // 86400)} d ago"
    return time.strftime("%b %d, %Y", time.localtime(t))


def tilde(path):
    home = str(Path.home())
    s = str(path)
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s


def natural_key(name):
    # "Episode 2" sorts before "Episode 10".
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", name)]


def icon_for(path: Path, is_dir=None):
    if path.is_dir() if is_dir is None else is_dir:
        return Gio.ThemedIcon.new("folder-symbolic")
    ctype, _ = Gio.content_type_guess(path.name, None)
    return Gio.content_type_get_symbolic_icon(ctype)


def soffice_path():
    return shutil.which("soffice") or shutil.which("libreoffice")


def detect_kind(path: Path):
    ext = path.suffix.lower().lstrip(".")
    if path.name.lower().endswith((".tar.gz", ".tar.xz", ".tar.bz2")):
        return "archive"
    if ext in WEB_IMAGES:
        return "image"
    if ext in OTHER_IMAGES:
        return "rawimage"
    if ext in AUDIO or ext in VIDEO:
        return "media"
    kind = KINDS.get(ext)
    if kind == "office" and not soffice_path():
        kind = "pptx" if ext in OFFICE_FALLBACK else "nooffice"
    if kind:
        return kind

    with open(path, "rb") as f:
        head = f.read(8192)
    if head.startswith(b"%PDF"):
        return "pdf"
    mime, _ = Gio.content_type_guess(str(path), head)
    mime = Gio.content_type_get_mime_type(mime) or ""
    if mime.startswith(("video/", "audio/")):
        return "media"
    if mime.startswith("image/"):
        return "rawimage"
    if b"\0" not in head:
        try:
            head.decode("utf-8")
            return "code"
        except UnicodeDecodeError:
            # Cut multibyte char at the 8 KB boundary is fine; anything else is binary.
            try:
                head[:-4].decode("utf-8")
                return "code"
            except UnicodeDecodeError:
                pass
    return "hex"


def web_memory_limit_mb():
    """A third of RAM, between 1.5 and 6 GB."""
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") >> 20
    except (ValueError, OSError):
        total = 8192
    return int(min(6144, max(1536, total // 3)))


def load_settings():
    try:
        return json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(data))
    except OSError:
        pass


class MediaServer:
    """Streams audio and video to WebKit over loopback HTTP.

    WebKit's GStreamer player only accepts http(s), file and blob URLs, so
    media can't go through lix://. Each file gets an unguessable token, the
    socket listens on 127.0.0.1 only, and Range requests make seeking work.
    """

    def __init__(self):
        self.files = {}  # token -> (Path, header patches)
        self.httpd = None

    def url_for(self, path: Path):
        if self.httpd is None:
            files = self.files

            class Handler(http.server.BaseHTTPRequestHandler):
                def do_HEAD(self):
                    self.serve(body=False)

                def do_GET(self):
                    self.serve(body=True)

                def serve(self, body):
                    path, patches = files.get(self.path.lstrip("/").split("?")[0], (None, []))
                    try:
                        size = path.stat().st_size
                    except (AttributeError, OSError):
                        self.send_error(404)
                        return
                    start, end = 0, size - 1
                    rng = self.headers.get("Range", "")
                    if rng.startswith("bytes="):
                        a, _, b = rng[6:].split(",")[0].partition("-")
                        try:
                            if a:
                                start, end = int(a), (min(int(b), size - 1) if b else size - 1)
                            else:
                                start = max(size - int(b), 0)
                        except ValueError:
                            pass
                        if start > end or start >= size:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.end_headers()
                            return
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    else:
                        self.send_response(200)
                    self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                    self.send_header("Content-Length", str(end - start + 1))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    if not body:
                        return
                    try:
                        with open(path, "rb") as f:
                            f.seek(start)
                            pos, left = start, end - start + 1
                            while left > 0:
                                chunk = f.read(min(left, 1 << 20))
                                if not chunk:
                                    break
                                self.wfile.write(media.apply_patches(chunk, pos, patches) if patches else chunk)
                                pos += len(chunk)
                                left -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        pass  # the player seeks by dropping connections

                def log_message(self, *args):
                    pass

            self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            self.httpd.daemon_threads = True
            threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        token = next((t for t, (p, _) in self.files.items() if p == path), None) or secrets.token_urlsafe(24)
        # Embedded subtitles stall WebKit's player; hide them and serve them as WebVTT instead.
        self.files[token] = (path, media.mask_patches(path))
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/{token}"


class DocumentServer:
    """Answers lix://local/... requests for every window.

    lix://local/app/<path>        bundled viewer files
    lix://local/doc/<id>          the opened file, raw
    lix://local/pdf/<id>          the file converted to PDF by LibreOffice
    lix://local/png/<id>          the image converted to PNG
    lix://local/list/<id>         archive listing as JSON
    lix://local/head/<id>?n=N     the first N bytes (hex view, huge text files)
    lix://local/rel/<id>/<path>   an image next to the document (Markdown)
    lix://local/siblings/<id>     the images in the document's folder (gallery)
    lix://local/subs/<id>         subtitle tracks of a video, as JSON
    lix://local/sub/<id>/<key>    one subtitle track as WebVTT
    """

    def __init__(self):
        self.docs = {}  # id -> Path

    def add(self, path: Path):
        doc_id = hashlib.sha1(str(path).encode()).hexdigest()[:16]
        self.docs[doc_id] = path
        return doc_id

    def handle(self, request):
        parts = urllib.parse.urlparse(request.get_uri())
        route, _, rest = parts.path.lstrip("/").partition("/")
        rest = urllib.parse.unquote(rest)
        try:
            if route == "app":
                target = (WEB_DIR / rest).resolve()
                if WEB_DIR not in target.parents or not target.is_file():
                    raise FileNotFoundError(rest)
                self._finish_file(request, target, MIME.get(target.suffix, "application/octet-stream"))
                return
            doc_id, _, sub = rest.partition("/")
            path = self.docs.get(doc_id)
            if path is None:
                raise FileNotFoundError(rest)
            if route == "doc":
                self._finish_file(request, path, mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            elif route == "head":
                n = min(int(urllib.parse.parse_qs(parts.query).get("n", ["65536"])[0]), 16 << 20)
                with open(path, "rb") as f:
                    self._finish_bytes(request, f.read(n), "application/octet-stream")
            elif route == "rel":
                target = (path.parent / sub).resolve()
                mime = mimetypes.guess_type(target.name)[0] or ""
                if not mime.startswith("image/") or not target.is_file():
                    raise FileNotFoundError(sub)
                self._finish_file(request, target, mime)
            elif route == "pdf":
                self._convert_pdf(request, path)
            elif route == "png":
                self._in_thread(request, lambda: (self._to_png(path), "image/png"))
            elif route == "siblings":
                self._finish_bytes(request, json.dumps(self._siblings(path)).encode(), "application/json")
            elif route == "subs":
                self._in_thread(request, lambda: (json.dumps(media.subtitle_list(path)).encode(), "application/json"))
            elif route == "sub":
                self._in_thread(request, lambda: (media.subtitle_vtt(path, sub).encode(), "text/vtt"))
            elif route == "list":
                self._in_thread(request, lambda: (json.dumps(list_archive(path)).encode(), "application/json"))
            else:
                raise FileNotFoundError(route)
        except Exception as exc:  # report every failure to the page
            self._fail(request, exc)

    def _siblings(self, path):
        items = []
        try:
            names = sorted((e.name for e in os.scandir(path.parent) if e.is_file() and not e.name.startswith(".")),
                           key=natural_key)
        except OSError:
            names = [path.name]
        for name in names:
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext in WEB_IMAGES or ext in OTHER_IMAGES:
                p = path.parent / name
                items.append({"id": self.add(p), "name": name, "kind": "image" if ext in WEB_IMAGES else "rawimage",
                              "size": p.stat().st_size})
        index = next((i for i, it in enumerate(items) if it["name"] == path.name), 0)
        return {"items": items, "index": index}

    def _finish_file(self, request, path, mime):
        stream = Gio.File.new_for_path(str(path)).read(None)
        request.finish(stream, path.stat().st_size, mime)

    def _finish_bytes(self, request, data, mime):
        stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
        request.finish(stream, len(data), mime)

    def _fail(self, request, exc):
        request.finish_error(GLib.Error.new_literal(GLib.file_error_quark(), str(exc), GLib.FileError.FAILED))

    def _in_thread(self, request, job):
        def run():
            try:
                data, mime = job()
                GLib.idle_add(self._finish_bytes, request, data, mime)
            except Exception as exc:
                GLib.idle_add(self._fail, request, exc)
        threading.Thread(target=run, daemon=True).start()

    def _to_png(self, path):
        texture = Gdk.Texture.new_from_filename(str(path))
        return texture.save_to_png_bytes().get_data()

    def _convert_pdf(self, request, path):
        st = path.stat()
        key = hashlib.sha1(f"{path}:{st.st_mtime_ns}:{st.st_size}".encode()).hexdigest()
        out_pdf = CACHE_DIR / f"{key}.pdf"
        if out_pdf.exists():
            self._finish_file(request, out_pdf, "application/pdf")
            return
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="convert-", dir=CACHE_DIR))
        # Own profile so conversion works while the user has LibreOffice open.
        profile = (CACHE_DIR / "lo-profile").as_uri()
        argv = [soffice_path(), f"-env:UserInstallation={profile}", "--headless",
                "--convert-to", "pdf", "--outdir", str(work), str(path)]
        proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)

        def done(proc, result):
            try:
                proc.wait_finish(result)
                produced = next(work.glob("*.pdf"), None)
                if produced is None:
                    raise RuntimeError("LibreOffice could not convert this file")
                produced.replace(out_pdf)
                self._finish_file(request, out_pdf, "application/pdf")
            except Exception as exc:
                self._fail(request, exc)
            finally:
                shutil.rmtree(work, ignore_errors=True)

        proc.wait_async(None, done)


def list_archive(path: Path):
    entries = []
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                entries.append({"name": info.filename, "size": info.file_size,
                                "packed": info.compress_size, "dir": info.is_dir()})
    elif tarfile.is_tarfile(path):
        with tarfile.open(path) as t:
            for info in t:
                entries.append({"name": info.name, "size": info.size, "dir": info.isdir()})
    else:
        raise ValueError("Not a zip or tar archive")
    return entries


class ViewerWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Lix View")
        self.app = app
        self.path = None
        self.folder = None
        self.folder_entries = []  # Paths shown in the sidebar, in row order
        self.folder_rows = []  # (Path, is_dir) for those rows
        self.rows_stale = False  # rows not built yet: the sidebar was hidden
        self.folder_files = []
        self.pip = None
        self.page_ready = False
        self.set_default_size(1100, 820)

        self.title = Adw.WindowTitle(title="Lix View")
        header = Adw.HeaderBar(title_widget=self.title)

        self.sidebar_btn = Gtk.ToggleButton(icon_name="sidebar-show-symbolic", tooltip_text="Browse folder (F9)")
        header.pack_start(self.sidebar_btn)
        open_btn = Gtk.Button(icon_name="document-open-symbolic", tooltip_text="Open (Ctrl+O)")
        open_btn.connect("clicked", lambda *_: self.choose_file())
        header.pack_start(open_btn)
        self.home_btn = Gtk.Button(icon_name="go-home-symbolic", tooltip_text="Home: recent files", visible=False)
        self.home_btn.connect("clicked", lambda *_: self.show_home())
        header.pack_start(self.home_btn)

        menu = Gio.Menu()
        menu.append("Open Folder…", "app.open-folder")
        menu.append("Recent Files", "win.home")
        menu.append("Open With Default App", "win.external")
        menu.append("Show in Folder", "win.folder")
        menu.append("Keyboard Shortcuts", "app.shortcuts")
        menu.append("Support on Patreon", "app.patreon")
        menu.append("About Lix View", "app.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))

        self.theme_btn = Gtk.Button(tooltip_text="Toggle dark mode (Ctrl+D)")
        self.theme_btn.connect("clicked", lambda *_: app.toggle_dark())
        header.pack_end(self.theme_btn)

        support = Gtk.Button(child=Adw.ButtonContent(icon_name="emblem-favorite-symbolic", label="Support"),
                             tooltip_text="Support Lix View on Patreon", action_name="app.patreon")
        support.add_css_class("patreon")
        header.pack_end(support)

        self.webview = self._make_webview(self._on_message)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._make_home(), "empty")
        self.stack.add_named(self.webview, "view")

        self.split = Adw.OverlaySplitView(sidebar=self._make_sidebar(), content=self.stack, show_sidebar=False,
                                          min_sidebar_width=220, max_sidebar_width=340)
        self.split.bind_property("show-sidebar", self.sidebar_btn, "active",
                                 GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self.split.connect("notify::show-sidebar", self._on_sidebar_toggled)

        view = Adw.ToolbarView(content=self.split)
        view.add_top_bar(header)
        self.set_content(view)

        # NVIDIA's EGL driver can segfault while the web process runs its exit handlers;
        # killing the process on close skips them.
        self.connect("close-request", lambda *_: self.webview.terminate_web_process() and False)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

        for name, cb in (("external", self._open_external), ("folder", self._show_folder),
                         ("home", lambda *_: self.show_home()),
                         ("sidebar", lambda *_: self.split.set_show_sidebar(not self.split.get_show_sidebar())),
                         ("next-file", lambda *_: self.step_file(1)), ("prev-file", lambda *_: self.step_file(-1))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.add_action(action)

        self.sync_theme()
        self.refresh_recent()

    def _make_home(self):
        logo = Gtk.Image(icon_name=APP_ID, pixel_size=96)
        title = Gtk.Label(label="Lix View")
        title.add_css_class("title-1")
        sub = Gtk.Label(label="Documents, books, slides, images, audio and video.\nDrop a file or folder anywhere in this window.",
                        justify=Gtk.Justification.CENTER)
        sub.add_css_class("dim-label")

        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, margin_top=6)
        for label, icon, cb, primary in (("Open File…", "document-open-symbolic", self.choose_file, True),
                                         ("Open Folder…", "folder-open-symbolic", self.choose_folder, False)):
            b = Gtk.Button(child=Adw.ButtonContent(icon_name=icon, label=label))
            b.add_css_class("pill")
            if primary:
                b.add_css_class("suggested-action")
            b.connect("clicked", lambda _b, cb=cb: cb())
            buttons.append(b)

        heading = Gtk.Label(label="Recent", xalign=0, hexpand=True)
        heading.add_css_class("heading")
        clear = Gtk.Button(label="Clear History", tooltip_text="Forget all recent files")
        clear.add_css_class("flat")
        clear.connect("clicked", lambda *_: self.app.forget_recent(None))
        head = Gtk.Box(margin_top=18)
        head.append(heading)
        head.append(clear)
        self.recent_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.recent_list.add_css_class("boxed-list")
        self.recent_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.recent_box.append(head)
        self.recent_box.append(self.recent_list)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=40, margin_bottom=40,
                      margin_start=20, margin_end=20)
        for w in (logo, title, sub, buttons, self.recent_box):
            box.append(w)
        return Gtk.ScrolledWindow(child=Adw.Clamp(maximum_size=640, child=box),
                                  hscrollbar_policy=Gtk.PolicyType.NEVER)

    def refresh_recent(self):
        self.recent_list.remove_all()
        items = self.app.recent()
        for item in items:
            p = Path(item["path"])
            is_dir = p.is_dir()
            row = Adw.ActionRow(title=p.name or str(p), subtitle=f"{tilde(p.parent)}  ·  {time_ago(item['time'])}",
                                activatable=True, use_markup=False, title_lines=1, subtitle_lines=1)
            row.add_prefix(Gtk.Image(gicon=icon_for(p, is_dir)))
            if is_dir:
                row.add_suffix(Gtk.Label(label="Folder", css_classes=["dim-label", "caption"]))
            forget = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text="Remove from history", css_classes=["flat", "circular"])
            forget.connect("clicked", lambda _b, p=p: self.app.forget_recent(p))
            row.add_suffix(forget)
            row.connect("activated", lambda _r, p=p: self.open_path(p))
            self.recent_list.append(row)
        self.recent_box.set_visible(bool(items))

    def _make_sidebar(self):
        self.folder_title = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.folder_title.add_css_class("heading")
        up = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Parent folder", css_classes=["flat"])
        up.connect("clicked", lambda *_: self.folder and self.set_folder(self.folder.parent))
        pick = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Open folder… (Ctrl+Shift+O)",
                          css_classes=["flat"])
        pick.connect("clicked", lambda *_: self.choose_folder())
        top = Gtk.Box(spacing=2, margin_top=6, margin_bottom=6, margin_start=12, margin_end=6)
        for w in (self.folder_title, up, pick):
            top.append(w)

        self.files_list = Gtk.ListBox()
        self.files_list.add_css_class("navigation-sidebar")
        self.files_list.connect("row-activated", self._on_file_row)
        self.folder_empty = Gtk.Label(label="This folder is empty", margin_top=24, visible=False)
        self.folder_empty.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(top)
        box.append(Gtk.Separator())
        box.append(self.folder_empty)
        box.append(Gtk.ScrolledWindow(child=self.files_list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        return box

    def _on_sidebar_toggled(self, *_):
        if not self.split.get_show_sidebar():
            return
        if self.folder is None:
            self.set_folder(self.path.parent if self.path else Path.home())
        elif self.rows_stale:
            self._fill_rows()

    def set_folder(self, folder: Path):
        self.folder = folder
        self.folder_title.set_label(folder.name or str(folder))
        self.folder_title.set_tooltip_text(tilde(folder))
        try:
            entries = [e for e in os.scandir(folder) if not e.name.startswith(".")]
        except OSError:
            entries = []
        dirs, files = [], []
        for e in entries:
            try:
                (dirs if e.is_dir() else files).append(e)
            except OSError:
                pass
        dirs.sort(key=lambda e: natural_key(e.name))
        files.sort(key=lambda e: natural_key(e.name))
        self.folder_files = [Path(f.path) for f in files]
        self.folder_rows = ([(Path(d.path), True) for d in dirs] + [(p, False) for p in self.folder_files])[:3000]
        self.folder_entries = [p for p, _ in self.folder_rows]
        # Building rows is the slow part; skip it until the sidebar is on screen.
        self.rows_stale = True
        if self.split.get_show_sidebar():
            self._fill_rows()
        else:
            self.files_list.remove_all()

    def _fill_rows(self):
        self.rows_stale = False
        self.files_list.remove_all()
        for p, is_dir in self.folder_rows:
            row = Gtk.Box(spacing=10)
            row.append(Gtk.Image(gicon=icon_for(p, is_dir)))
            row.append(Gtk.Label(label=p.name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE))
            self.files_list.append(Gtk.ListBoxRow(child=row, tooltip_text=p.name))
        self.folder_empty.set_visible(not self.folder_rows)
        self._select_current()

    def _select_current(self):
        if self.rows_stale:
            return
        try:
            row = self.files_list.get_row_at_index(self.folder_entries.index(self.path))
        except ValueError:
            row = None
        self.files_list.select_row(row)

    def _on_file_row(self, listbox, row):
        p = self.folder_entries[row.get_index()]
        if p.is_dir():
            self.set_folder(p)
        else:
            self.open_path(p)

    def step_file(self, step, kind=None):
        files = self.folder_files
        if kind == "media":  # playlist: skip everything that isn't audio or video
            files = [p for p in files if p == self.path or p.suffix.lower().lstrip(".") in AUDIO | VIDEO]
        if self.path not in files:
            return
        i = files.index(self.path) + step
        if 0 <= i < len(files):
            self.open_path(files[i])

    def open_folder(self, folder: Path):
        self.set_folder(folder)
        self.split.set_show_sidebar(True)
        self.app.add_recent(folder)

    def choose_folder(self):
        dialog = Gtk.FileDialog(title="Open Folder")
        if self.folder or self.path:
            dialog.set_initial_folder(Gio.File.new_for_path(str(self.folder or self.path.parent)))

        def done(dialog, result):
            try:
                f = dialog.select_folder_finish(result)
            except GLib.Error:
                return
            if f and f.get_path():
                self.open_folder(Path(f.get_path()))

        dialog.select_folder(self, None, done)

    def show_home(self):
        self.path = None
        self.webview.load_uri("about:blank")  # stops audio and video
        self.title.set_title("Lix View")
        self.title.set_subtitle("")
        self.set_title("Lix View")
        self.home_btn.set_visible(False)
        self.stack.set_visible_child_name("empty")
        self.refresh_recent()
        self._select_current()

    def _make_webview(self, on_message):
        settings = WebKit.Settings(
            enable_developer_extras=bool(os.environ.get("LIXVIEW_DEBUG")),
            enable_back_forward_navigation_gestures=False,
            enable_webaudio=False,
            enable_webrtc=False,
            enable_media_stream=False,
            javascript_can_access_clipboard=False,
            enable_smooth_scrolling=True,
            # GPU compositing keeps scrolling at 60 fps (software is ~15 fps). LIXVIEW_GPU=0 turns it off.
            hardware_acceleration_policy=(WebKit.HardwareAccelerationPolicy.NEVER if os.environ.get("LIXVIEW_GPU") == "0"
                                          else WebKit.HardwareAccelerationPolicy.ALWAYS),
        )
        # Opening a video is the user's request to play it.
        policies = WebKit.WebsitePolicies(autoplay=WebKit.AutoplayPolicy.ALLOW)
        webview = WebKit.WebView(web_context=self.app.web_context, settings=settings, website_policies=policies,
                                 vexpand=True, hexpand=True)
        webview.connect("decide-policy", self._on_policy)
        webview.connect("web-process-terminated", self._on_web_process_terminated)
        webview.connect("load-changed", self._on_load_changed)
        webview.connect("context-menu", self._on_context_menu)
        # The page talks back through window.webkit.messageHandlers.lix (gallery, playlist, PiP).
        ucm = webview.get_user_content_manager()
        ucm.register_script_message_handler("lix", None)
        ucm.connect("script-message-received::lix", lambda _m, value: on_message(_parse_message(value)))
        return webview

    def _on_message(self, msg):
        cmd = msg.get("cmd")
        if cmd == "current":  # the gallery moved to another image
            path = self.app.server.docs.get(str(msg.get("id")))
            if path:
                self._show_title(path)
                self.path = path
                self._select_current()
        elif cmd == "step":
            self.step_file(1 if msg.get("dir", 1) > 0 else -1, msg.get("kind"))
        elif cmd == "pip" and self.path:
            self.open_pip(float(msg.get("t") or 0))
        elif cmd == "pip-return" and self.pip:
            self.pip.close()

    def open_pip(self, t):
        if self.pip:
            self.pip.close()
        self.pip = PipWindow(self, self.path, t)
        self.pip.present()

    def pip_closed(self, t):
        self.pip = None
        self.run_js(f"window.lix && lix.pipClosed && lix.pipClosed({t:.3f})")

    # Keep the page inside lix:// and blob:; hand real links to the desktop.
    def _on_policy(self, webview, decision, decision_type):
        if decision_type not in (WebKit.PolicyDecisionType.NAVIGATION_ACTION,
                                 WebKit.PolicyDecisionType.NEW_WINDOW_ACTION):
            return False
        nav = decision.get_navigation_action()
        uri = nav.get_request().get_uri()
        scheme = uri.split(":", 1)[0].lower()
        if scheme in ("lix", "blob", "about", "data") and decision_type == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        decision.ignore()
        if scheme in ("http", "https", "mailto") and nav.is_user_gesture():
            Gtk.UriLauncher.new(uri).launch(self, None, None, None)
        return True

    def _on_context_menu(self, webview, menu, hit):
        # Drop navigation items (Back, Reload, Open Link…): this is a viewer, not a browser.
        keep = {WebKit.ContextMenuAction.COPY, WebKit.ContextMenuAction.SELECT_ALL,
                WebKit.ContextMenuAction.COPY_IMAGE_TO_CLIPBOARD,
                WebKit.ContextMenuAction.INSPECT_ELEMENT}
        for item in list(menu.get_items()):
            if item.get_stock_action() not in keep:
                menu.remove(item)
        return menu.get_n_items() == 0

    def _on_web_process_terminated(self, webview, reason):
        if reason == WebKit.WebProcessTerminationReason.TERMINATED_BY_API:
            return  # window closing
        heading = "File too large to display" if reason == WebKit.WebProcessTerminationReason.EXCEEDED_MEMORY_LIMIT \
            else "The viewer stopped"
        body = ("Lix View stopped rendering this file before it used up your system's memory."
                if reason == WebKit.WebProcessTerminationReason.EXCEEDED_MEMORY_LIMIT
                else "The page renderer crashed while showing this file.")
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("ok", "OK")
        dialog.present(webview.get_root())
        if webview is self.webview:
            self.show_home()

    def _on_load_changed(self, webview, event):
        if event == WebKit.LoadEvent.FINISHED:
            self.page_ready = True

    def _on_drop(self, target, value, x, y):
        files = value.get_files()
        if files:
            self.open_path(Path(files[0].get_path()))
            for f in files[1:]:
                self.app.open_in_new_window(Path(f.get_path()))
        return True

    def choose_file(self):
        dialog = Gtk.FileDialog(title="Open Document")
        if self.path:
            dialog.set_initial_folder(Gio.File.new_for_path(str(self.path.parent)))

        def done(dialog, result):
            try:
                f = dialog.open_finish(result)
            except GLib.Error:
                return
            if f and f.get_path():
                self.open_path(Path(f.get_path()))

        dialog.open(self, None, done)

    def open_path(self, path: Path):
        path = path.resolve()
        if path.is_dir():
            self.open_folder(path)
            return
        if not path.is_file():
            toast_err = Adw.AlertDialog(heading="Can't open file", body=f"{path} does not exist.")
            toast_err.add_response("ok", "OK")
            toast_err.present(self)
            return
        self.path = path
        self._show_title(path)
        self.page_ready = False
        self.webview.load_uri(self.view_uri(path))
        self.stack.set_visible_child_name("view")
        self.home_btn.set_visible(True)
        self.webview.grab_focus()
        if self.folder != path.parent:
            self.set_folder(path.parent)
        else:
            self._select_current()
        self.app.add_recent(path)
        Gtk.RecentManager.get_default().add_item(path.as_uri())

    def view_uri(self, path, extra=None):
        kind = detect_kind(path)
        query = urllib.parse.urlencode({
            "id": self.app.server.add(path), "kind": kind, "name": path.name,
            "ext": path.suffix.lower().lstrip("."), "size": path.stat().st_size,
            "theme": "dark" if self.app.is_dark() else "light",
            **({"media": self.app.media.url_for(path)} if kind == "media" else {}),
            **(extra or {}),
        })
        return f"lix://local/app/viewer.html?{query}"

    def _show_title(self, path):
        self.title.set_title(path.name)
        self.title.set_subtitle(human_size(path.stat().st_size))
        self.set_title(f"{path.name} — Lix View")

    def run_js(self, code):
        if self.path:
            self.webview.evaluate_javascript(code, -1, None, None, None, None, None)

    def sync_theme(self):
        dark = self.app.is_dark()
        self.theme_btn.set_icon_name("weather-clear-symbolic" if dark else "weather-clear-night-symbolic")
        rgba = Gdk.RGBA()
        rgba.parse("#1b1b1f" if dark else "#f6f5f4")
        self.webview.set_background_color(rgba)
        self.run_js(f"window.lix && lix.setTheme({'true' if dark else 'false'})")

    def _open_external(self, *_):
        if self.path:
            Gtk.FileLauncher.new(Gio.File.new_for_path(str(self.path))).launch(self, None, None, None)

    def _show_folder(self, *_):
        if self.path:
            Gtk.FileLauncher.new(Gio.File.new_for_path(str(self.path))).open_containing_folder(self, None, None, None)


def _parse_message(value):
    try:
        msg = json.loads(value.to_string())
    except (TypeError, ValueError):
        return {}
    return msg if isinstance(msg, dict) else {}


def keep_above(title):
    """Ask KWin to keep a window on top. Wayland has no app-side API for this; KDE has scripting."""
    if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        return
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        script = CACHE_DIR / "keep-above.js"
        script.write_text("for (const w of (workspace.windowList ? workspace.windowList() : workspace.clientList()))"
                          f" if (w.caption.startsWith({json.dumps(title)})) w.keepAbove = true;")
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)

        def call(path, iface, method, args=None, reply=None):
            return bus.call_sync("org.kde.KWin", path, iface, method, args, reply, Gio.DBusCallFlags.NONE, 1000, None)

        name = "lixview-keep-above"
        call("/Scripting", "org.kde.kwin.Scripting", "unloadScript", GLib.Variant("(s)", (name,)))
        sid = call("/Scripting", "org.kde.kwin.Scripting", "loadScript", GLib.Variant("(ss)", (str(script), name)),
                   GLib.VariantType("(i)"))[0]
        for path in (f"/Scripting/Script{sid}", f"/{sid}"):  # KWin 6, KWin 5
            try:
                call(path, "org.kde.kwin.Script", "run")
                break
            except GLib.Error:
                pass
    except (GLib.Error, OSError):
        pass  # not fatal: the window just isn't pinned


class PipWindow(Adw.Window):
    """A small window that keeps playing the video while you do something else."""

    TITLE = "Picture in Picture — Lix View"

    def __init__(self, owner, path, t):
        super().__init__(application=owner.app, title=self.TITLE, default_width=520, default_height=330)
        self.owner, self.t = owner, t
        self.webview = owner._make_webview(self._on_message)
        black = Gdk.RGBA()
        black.parse("#000000")
        self.webview.set_background_color(black)
        back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back to the main window")
        back.connect("clicked", lambda *_: self.close())
        header = Adw.HeaderBar(show_title=False)
        header.pack_start(back)
        view = Adw.ToolbarView(content=self.webview, top_bar_style=Adw.ToolbarStyle.FLAT)
        view.add_top_bar(header)
        self.set_content(view)
        self.webview.load_uri(owner.view_uri(path, {"pip": 1, "t": f"{t:.3f}"}))
        self.connect("close-request", self._on_close)
        GLib.timeout_add(400, lambda: keep_above(self.TITLE) and False)

    def _on_message(self, msg):
        if msg.get("cmd") == "pip-time":
            self.t = float(msg.get("t") or 0)
        elif msg.get("cmd") == "pip-return":
            self.close()

    def _on_close(self, *_):
        self.owner.pip_closed(self.t)
        self.webview.terminate_web_process()
        return False


MEDIA_KEYS = [("Play / pause", "space"), ("Back / forward 5 s", "Left Right"), ("Back / forward 30 s", "<Shift>Left <Shift>Right"),
              ("Back / forward 10 s", "j l"), ("Volume", "Up Down"), ("Mute", "m"), ("Subtitles", "c"),
              ("Picture in picture", "p"), ("Fullscreen", "f"), ("Slower / faster", "bracketleft bracketright"),
              ("Jump to 10%…90%", "1 9"), ("Previous / next file", "Page_Up Page_Down"),
              ("Frame step (paused)", "comma period")]
IMAGE_KEYS = [("Previous / next image", "Left Right"), ("Slideshow", "space"), ("Fullscreen", "f"),
              ("First / last image", "Home End"), ("Slideshow slower / faster", "minus plus")]


class LixViewApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.server = DocumentServer()
        self.media = MediaServer()
        self.settings = load_settings()

    def do_startup(self):
        Adw.Application.do_startup(self)
        # Installed builds get the icon from /usr/share/icons; source checkouts use packaging/icons.
        dev_icons = Path(__file__).resolve().parent.parent / "packaging" / "icons"
        if dev_icons.is_dir():
            Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(dev_icons))
        Gtk.Window.set_default_icon_name(APP_ID)
        # A runaway page (a huge file) gets its web process killed at this size instead of
        # pushing the whole desktop into swap.
        pressure = WebKit.MemoryPressureSettings.new()
        pressure.set_memory_limit(web_memory_limit_mb())
        pressure.set_kill_threshold(1.0)  # off by default
        pressure.set_poll_interval(2)  # the default 30 s is long enough to fill RAM
        ctx = self.web_context = WebKit.WebContext(memory_pressure_settings=pressure)
        ctx.register_uri_scheme("lix", self.server.handle)
        sec = ctx.get_security_manager()
        sec.register_uri_scheme_as_secure("lix")
        sec.register_uri_scheme_as_cors_enabled("lix")
        ctx.set_cache_model(WebKit.CacheModel.DOCUMENT_VIEWER)

        style = Adw.StyleManager.get_default()
        scheme = {"dark": Adw.ColorScheme.FORCE_DARK, "light": Adw.ColorScheme.FORCE_LIGHT}
        style.set_color_scheme(scheme.get(self.settings.get("theme", "dark"), Adw.ColorScheme.DEFAULT))
        style.connect("notify::dark", lambda *_: [w.sync_theme() for w in self.get_windows()
                                                  if isinstance(w, ViewerWindow)])

        def action(name, cb, accels):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
            self.set_accels_for_action(f"app.{name}", accels)

        def js(code):
            return lambda *_: (w := self.viewer()) and w.run_js(code)

        action("open", lambda *_: (w := self.viewer()) and w.choose_file(), ["<Control>o"])
        action("open-folder", lambda *_: (w := self.viewer()) and w.choose_folder(), ["<Control><Shift>o"])
        self.set_accels_for_action("win.sidebar", ["F9"])
        self.set_accels_for_action("win.next-file", ["<Alt>Right", "<Control>Page_Down"])
        self.set_accels_for_action("win.prev-file", ["<Alt>Left", "<Control>Page_Up"])
        action("new-window", lambda *_: self.open_in_new_window(None), ["<Control>n"])
        action("dark", lambda *_: self.toggle_dark(), ["<Control>d"])
        action("close", lambda *_: (w := self.get_active_window()) and w.close(), ["<Control>w"])
        action("quit", lambda *_: self.quit(), ["<Control>q"])
        action("fullscreen", self._toggle_fullscreen, ["F11"])
        action("zoom-in", js("lix.zoom(1)"), ["<Control>plus", "<Control>equal", "<Control>KP_Add"])
        action("zoom-out", js("lix.zoom(-1)"), ["<Control>minus", "<Control>KP_Subtract"])
        action("zoom-reset", js("lix.zoom(0)"), ["<Control>0"])
        action("find", js("lix.find()"), ["<Control>f"])
        action("about", self._about, [])
        action("patreon", lambda *_: Gtk.UriLauncher.new(PATREON_URL).launch(self.get_active_window(), None, None, None), [])

        css = Gtk.CssProvider()
        css.load_from_string(".patreon { color: #ff5a5f; font-weight: 600; }"
                             " .patreon-pill { background: #ff424d; color: white; }"
                             " .patreon-pill:hover { background: #ff5a63; }")
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        action("shortcuts", self._shortcuts, ["<Control>question"])

    def viewer(self):
        """The active main window (a PiP window counts as its owner)."""
        w = self.get_active_window()
        return w.owner if isinstance(w, PipWindow) else w

    def do_activate(self):
        self.open_in_new_window(None)

    def do_shutdown(self):
        for w in self.get_windows():
            if isinstance(w, (ViewerWindow, PipWindow)):
                w.webview.terminate_web_process()
        Adw.Application.do_shutdown(self)

    def do_open(self, files, n_files, hint):
        for f in files:
            if f.get_path():  # files and folders
                self.open_in_new_window(Path(f.get_path()))

    def open_in_new_window(self, path):
        # Reuse an empty window instead of stacking a second one.
        win = next((w for w in self.get_windows() if isinstance(w, ViewerWindow) and w.path is None), None)
        win = win or ViewerWindow(self)
        if path:
            win.open_path(path)
        win.present()

    def recent(self):
        return [r for r in self.settings.get("recent", []) if os.path.exists(r.get("path", ""))]

    def add_recent(self, path: Path):
        items = [r for r in self.settings.get("recent", []) if r.get("path") != str(path)]
        self.settings["recent"] = [{"path": str(path), "time": time.time()}] + items[:RECENT_MAX - 1]
        save_settings(self.settings)
        self._recent_changed()

    def forget_recent(self, path):
        """Drop one entry, or the whole history when path is None."""
        self.settings["recent"] = [r for r in self.settings.get("recent", [])
                                   if path is not None and r.get("path") != str(path)]
        save_settings(self.settings)
        self._recent_changed()

    def _recent_changed(self):
        for w in self.get_windows():
            if isinstance(w, ViewerWindow) and w.path is None:
                w.refresh_recent()

    def is_dark(self):
        return Adw.StyleManager.get_default().get_dark()

    def toggle_dark(self):
        dark = not self.is_dark()
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT)
        self.settings["theme"] = "dark" if dark else "light"
        save_settings(self.settings)

    def _toggle_fullscreen(self, *_):
        w = self.get_active_window()
        if w:
            w.unfullscreen() if w.is_fullscreen() else w.fullscreen()

    def _about(self, *_):
        dialog = Adw.AboutDialog(application_name="Lix View", application_icon=APP_ID, version=VERSION,
                                 developer_name=DEVELOPER,
                                 copyright=f"© 2026 {DEVELOPER}", license_type=Gtk.License.MIT_X11,
                                 comments="A small viewer for documents, books, spreadsheets, slides and images.")
        dialog.add_link("Support me on Patreon", PATREON_URL)
        dialog.present(self.get_active_window())
        self._add_patreon_pill(dialog)  # its widgets only exist once presented

    def _add_patreon_pill(self, dialog):
        """Put a Patreon button under the version badge (libadwaita has no slot for one)."""
        def find(widget):
            if "app-version" in widget.get_css_classes():
                return widget
            child = widget.get_first_child()
            while child:
                hit = find(child)
                if hit:
                    return hit
                child = child.get_next_sibling()
            return None

        badge = find(dialog)
        box = badge.get_parent() if badge else None
        if not isinstance(box, Gtk.Box):
            return  # layout changed upstream; the Details page still has the link
        pill = Gtk.Button(child=Adw.ButtonContent(icon_name="emblem-favorite-symbolic", label="Support me on Patreon"),
                          halign=Gtk.Align.CENTER, margin_top=6, action_name="app.patreon")
        pill.add_css_class("pill")
        pill.add_css_class("patreon-pill")
        box.insert_child_after(pill, badge)

    def _shortcuts(self, *_):
        rows = [("Open file", "<Control>o"), ("Open folder", "<Control><Shift>o"), ("Browse folder sidebar", "F9"),
                ("Previous / next file in folder", "<Alt>Left <Alt>Right"),
                ("New window", "<Control>n"), ("Toggle dark mode", "<Control>d"),
                ("Find in document", "<Control>f"), ("Zoom in", "<Control>plus"), ("Zoom out", "<Control>minus"),
                ("Reset zoom", "<Control>0"), ("Previous / next page", "Left Right"), ("Fullscreen", "F11"),
                ("Close window", "<Control>w"), ("Quit", "<Control>q")]
        if not hasattr(Adw, "ShortcutsDialog"):  # libadwaita < 1.8
            dialog = Adw.AlertDialog(heading="Keyboard Shortcuts",
                                     body="\n".join(f"{t}: {Gtk.accelerator_get_label(*Gtk.accelerator_parse(a.split()[0]))}"
                                                    for t, a in rows))
            dialog.add_response("ok", "Close")
            dialog.present(self.get_active_window())
            return
        dialog = Adw.ShortcutsDialog()
        for name, items in (("General", rows), ("Audio and Video", MEDIA_KEYS), ("Images", IMAGE_KEYS)):
            section = Adw.ShortcutsSection(title=name)
            for title, accel in items:
                section.add(Adw.ShortcutsItem(title=title, accelerator=accel))
            dialog.add(section)
        dialog.present(self.get_active_window())


def main():
    GLib.set_application_name("Lix View")
    return LixViewApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
