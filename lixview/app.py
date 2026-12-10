"""Lix View: a small, all-in-one document viewer for Linux.

The window is GTK4 + libadwaita. Documents are rendered inside a WebKit view
by the bundled web viewer (web/). Python serves the viewer and the opened
document through the private ``lix://`` URI scheme, and does the few jobs a
browser can't: LibreOffice conversion, exotic image decoding and archive
listings.
"""

import hashlib
import json
import mimetypes
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import urllib.parse
import zipfile
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, WebKit  # noqa: E402

APP_ID = "io.github.lixview.LixView"
VERSION = "1.1.0"
DEVELOPER = "LixTools"
PATREON_URL = "https://patreon.com/cw/LixTools"
WEB_DIR = Path(__file__).resolve().parent / "web"
CONFIG_FILE = Path(GLib.get_user_config_dir()) / "lixview" / "settings.json"
CACHE_DIR = Path(GLib.get_user_cache_dir()) / "lixview"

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


class DocumentServer:
    """Answers lix://local/... requests for every window.

    lix://local/app/<path>        bundled viewer files
    lix://local/doc/<id>          the opened file, raw
    lix://local/pdf/<id>          the file converted to PDF by LibreOffice
    lix://local/png/<id>          the image converted to PNG
    lix://local/list/<id>         archive listing as JSON
    lix://local/head/<id>?n=N     the first N bytes (hex view, huge text files)
    lix://local/rel/<id>/<path>   an image next to the document (Markdown)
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
            elif route == "list":
                self._in_thread(request, lambda: (json.dumps(list_archive(path)).encode(), "application/json"))
            else:
                raise FileNotFoundError(route)
        except Exception as exc:  # report every failure to the page
            self._fail(request, exc)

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
        self.page_ready = False
        self.set_default_size(1100, 820)

        self.title = Adw.WindowTitle(title="Lix View")
        header = Adw.HeaderBar(title_widget=self.title)

        open_btn = Gtk.Button(icon_name="document-open-symbolic", tooltip_text="Open (Ctrl+O)")
        open_btn.connect("clicked", lambda *_: self.choose_file())
        header.pack_start(open_btn)

        menu = Gio.Menu()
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

        self.webview = self._make_webview()

        open_big = Gtk.Button(label="Open File…", halign=Gtk.Align.CENTER)
        open_big.add_css_class("pill")
        open_big.add_css_class("suggested-action")
        open_big.connect("clicked", lambda *_: self.choose_file())
        empty = Adw.StatusPage(icon_name="folder-documents-symbolic", title="Open a document",
                               description="PDF, EPUB, Markdown, Office, PSD, images and more.\nDrop a file anywhere in this window.",
                               child=open_big)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(empty, "empty")
        self.stack.add_named(self.webview, "view")

        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(header)
        self.set_content(view)

        # NVIDIA's EGL driver can segfault while the web process runs its exit handlers;
        # killing the process on close skips them.
        self.connect("close-request", lambda *_: self.webview.terminate_web_process() and False)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

        for name, cb in (("external", self._open_external), ("folder", self._show_folder)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.add_action(action)

        self.sync_theme()

    def _make_webview(self):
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
        webview = WebKit.WebView(settings=settings, vexpand=True, hexpand=True)
        webview.connect("decide-policy", self._on_policy)
        webview.connect("load-changed", self._on_load_changed)
        webview.connect("context-menu", self._on_context_menu)
        return webview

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
        if not path.is_file():
            toast_err = Adw.AlertDialog(heading="Can't open file", body=f"{path} does not exist.")
            toast_err.add_response("ok", "OK")
            toast_err.present(self)
            return
        self.path = path
        kind = detect_kind(path)
        doc_id = self.app.server.add(path)
        query = urllib.parse.urlencode({
            "id": doc_id, "kind": kind, "name": path.name,
            "ext": path.suffix.lower().lstrip("."), "size": path.stat().st_size,
            "theme": "dark" if self.app.is_dark() else "light",
        })
        self.title.set_title(path.name)
        self.title.set_subtitle(human_size(path.stat().st_size))
        self.set_title(f"{path.name} — Lix View")
        self.page_ready = False
        self.webview.load_uri(f"lix://local/app/viewer.html?{query}")
        self.stack.set_visible_child_name("view")
        self.webview.grab_focus()
        Gtk.RecentManager.get_default().add_item(path.as_uri())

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


class LixViewApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.server = DocumentServer()
        self.settings = load_settings()

    def do_startup(self):
        Adw.Application.do_startup(self)
        # Installed builds get the icon from /usr/share/icons; source checkouts use packaging/icons.
        dev_icons = Path(__file__).resolve().parent.parent / "packaging" / "icons"
        if dev_icons.is_dir():
            Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(dev_icons))
        Gtk.Window.set_default_icon_name(APP_ID)
        ctx = WebKit.WebContext.get_default()
        ctx.register_uri_scheme("lix", self.server.handle)
        sec = ctx.get_security_manager()
        sec.register_uri_scheme_as_secure("lix")
        sec.register_uri_scheme_as_cors_enabled("lix")
        ctx.set_cache_model(WebKit.CacheModel.DOCUMENT_VIEWER)

        style = Adw.StyleManager.get_default()
        scheme = {"dark": Adw.ColorScheme.FORCE_DARK, "light": Adw.ColorScheme.FORCE_LIGHT}
        style.set_color_scheme(scheme.get(self.settings.get("theme", "dark"), Adw.ColorScheme.DEFAULT))
        style.connect("notify::dark", lambda *_: [w.sync_theme() for w in self.get_windows()])

        def action(name, cb, accels):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
            self.set_accels_for_action(f"app.{name}", accels)

        def js(code):
            return lambda *_: (w := self.get_active_window()) and w.run_js(code)

        action("open", lambda *_: (w := self.get_active_window()) and w.choose_file(), ["<Control>o"])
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

    def do_activate(self):
        self.open_in_new_window(None)

    def do_shutdown(self):
        for w in self.get_windows():
            if isinstance(w, ViewerWindow):
                w.webview.terminate_web_process()
        Adw.Application.do_shutdown(self)

    def do_open(self, files, n_files, hint):
        for f in files:
            if f.get_path():
                self.open_in_new_window(Path(f.get_path()))

    def open_in_new_window(self, path):
        # Reuse an empty window instead of stacking a second one.
        win = next((w for w in self.get_windows() if isinstance(w, ViewerWindow) and w.path is None), None)
        win = win or ViewerWindow(self)
        if path:
            win.open_path(path)
        win.present()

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
        rows = [("Open file", "<Control>o"), ("New window", "<Control>n"), ("Toggle dark mode", "<Control>d"),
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
        section = Adw.ShortcutsSection(title="General")
        for title, accel in rows:
            section.add(Adw.ShortcutsItem(title=title, accelerator=accel))
        dialog = Adw.ShortcutsDialog()
        dialog.add(section)
        dialog.present(self.get_active_window())


def main():
    GLib.set_application_name("Lix View")
    return LixViewApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
