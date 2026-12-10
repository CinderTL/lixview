"""Dev helper: open files in Lix View, save a screenshot of each and print page text.

usage: python3 tools/snap.py OUT_DIR [--dark] FILE...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lixview import app as lv  # noqa: E402
from gi.repository import Adw, GLib  # noqa: E402

out = Path(sys.argv[1])
dark = "--dark" in sys.argv
files = [Path(a) for a in sys.argv[2:] if a != "--dark"]
out.mkdir(parents=True, exist_ok=True)


class SnapApp(lv.LixViewApp):
    def do_activate(self):
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT)
        self.win = lv.ViewerWindow(self)
        self.win.set_default_size(1100, 800)
        self.win.present()
        self.queue = list(files)
        GLib.timeout_add(500, self.next)

    def next(self):
        if not self.queue:
            self.quit()
            return False
        self.cur = self.queue.pop(0)
        self.win.open_path(self.cur)
        GLib.timeout_add(6000 if self.cur.suffix in (".pptx", ".odt", ".epub") else 3000, self.shoot)
        return False

    def shoot(self):
        wv = self.win.webview

        def text_done(wv, res):
            try:
                val = wv.evaluate_javascript_finish(res).to_string()
            except GLib.Error as e:
                val = f"JS error {e.message}"
            print(f"== {self.cur.name}: {val[:300]!r}")

        wv.evaluate_javascript("document.body.innerText.replace(/\\s+/g,' ')", -1, None, None, None, text_done)

        def snap_done(wv, res):
            tex = wv.get_snapshot_finish(res)
            tex.save_to_png(str(out / f"{self.cur.name}{'-dark' if dark else ''}.png"))
            self.next()

        from gi.repository import WebKit
        wv.get_snapshot(WebKit.SnapshotRegion.VISIBLE, WebKit.SnapshotOptions.NONE, None, snap_done)
        return False


SnapApp().run([sys.argv[0]])
