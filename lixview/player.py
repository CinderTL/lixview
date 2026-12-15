"""Native audio and video player.

Video plays through GStreamer straight into a Gtk.Picture, outside WebKit. That lets the
GPU decode it (NVDEC, VA-API: WebKit's sandbox blocks those) and frames stay on the GPU,
so a film costs roughly a third of the CPU and half the memory of the web player. The web
view is shut down while this is on screen.

GStreamer is imported only when the first video opens.
"""

import os
import time
from pathlib import Path

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import media

Gst = None
SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 3]
# playbin flags: video, audio and software volume (which goes past 100%). Text (subtitles) is
# added when switched on. "Native video" would save ~2% CPU but stops subtitles from linking.
FLAG_TEXT = 0x4
FLAGS = 0x1 | 0x2 | 0x10
POSITIONS_MAX = 300

CSS = """
.lix-player { background: black; color: white; }
.lix-player .bar { background: linear-gradient(to bottom, transparent, alpha(black, 0.75)); padding: 28px 12px 8px; }
.lix-player .bar button, .lix-player .bar menubutton > button { color: white; min-width: 32px; min-height: 32px; }
.lix-player .bar button.on { background: alpha(white, 0.2); }
.lix-player scale.seek { padding: 0 4px; }
.lix-player scale.seek trough, .lix-player scale.volume trough { background: alpha(white, 0.25); min-height: 4px; }
.lix-player scale.seek highlight, .lix-player scale.volume highlight { background: @accent_bg_color; }
.lix-player scale.volume.boost highlight { background: @warning_bg_color; }
.lix-player .time { font-feature-settings: "tnum"; font-size: 12.5px; color: alpha(white, 0.85); }
.lix-player .osd-label { background: alpha(black, 0.65); color: white; border-radius: 999px; padding: 7px 14px; font-weight: 600; }
.lix-player .art .disc { font-size: 60px; min-width: 140px; min-height: 140px; border-radius: 28px;
  background: linear-gradient(145deg, mix(@accent_bg_color, #222, 0.45), #1d1d24); }
.lix-player .art .name { font-size: 20px; font-weight: 600; }
.lix-player .art .meta { color: alpha(white, 0.6); }
.lix-player .pip-top { background: linear-gradient(to top, transparent, alpha(black, 0.6)); padding: 6px; }
.lix-player .pip-play { min-width: 54px; min-height: 54px; border-radius: 999px; background: alpha(black, 0.55); }
.lix-player .pip-play:hover { background: alpha(black, 0.8); }
.lix-player .pip-bar { padding: 14px 6px 2px; background: linear-gradient(to bottom, transparent, alpha(black, 0.6)); }
.lix-player .in-pip { background: alpha(black, 0.85); }
"""


def ensure_gst(cache_dir: Path):
    """Import and start GStreamer, or return None if the GTK video sink is missing.

    The plugin registry lives in our cache: the system one is shared with WebKit's sandbox,
    which can't start CUDA and saves the NVIDIA decoders as having no features.
    """
    global Gst
    if Gst is not None:
        return Gst
    try:
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst as _Gst
    except (ImportError, ValueError):
        return None
    registry = cache_dir / "gstreamer-registry.bin"
    cache_dir.mkdir(parents=True, exist_ok=True)
    old = os.environ.get("GST_REGISTRY")
    os.environ["GST_REGISTRY"] = str(registry)
    try:
        _Gst.init(None)
    finally:  # web processes started later keep the system registry
        if old is None:
            os.environ.pop("GST_REGISTRY", None)
        else:
            os.environ["GST_REGISTRY"] = old
    reg = _Gst.Registry.get()
    if reg.find_plugin("nvcodec") and not reg.get_feature_list_by_plugin("nvcodec") and os.path.exists("/dev/nvidiactl"):
        # Scanned while CUDA was unavailable: rescan on the next start.
        try:
            registry.unlink()
        except OSError:
            pass
    if not all(_Gst.ElementFactory.find(n) for n in ("playbin", "gtk4paintablesink", "glsinkbin")):
        return None
    Gst = _Gst
    return Gst


def fmt_time(t):
    if t is None or t < 0:
        return "--:--"
    t = int(t)
    h, m, s = t // 3600, t // 60 % 60, t % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def icon_button(icon, tooltip, cb, css=None):
    b = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    b.add_css_class("flat")
    if css:
        b.add_css_class(css)
    b.connect("clicked", lambda *_: cb())
    return b


class Player(Gtk.Overlay):
    """One window's player. `owner` is the ViewerWindow: settings, next/previous file, PiP."""

    def __init__(self, owner, gst):
        super().__init__()
        self.owner = owner
        self.add_css_class("lix-player")
        self.path = None
        self.audio_only = False
        self.duration = None
        self.loop = False
        self.rate = 1.0
        self.level = 1.0
        self.muted = False
        self.scrubbing = 0
        self.seek_timer = self.idle_timer = self.osd_timer = self.tick = 0
        self.save_t = 0
        self.sub_files = []  # extra subtitle files loaded for this video (Paths)
        self.sub_choice = None  # ("embedded", index) | ("file", Path) | None
        self.sub_delay = 0.0
        self.pending_seek = None
        self.pip = None
        self.position = 0.0
        self.video_aspect = 16 / 9

        self.sink = gst.ElementFactory.make("gtk4paintablesink")
        glbin = gst.ElementFactory.make("glsinkbin")
        glbin.set_property("sink", self.sink)
        self.pb = gst.ElementFactory.make("playbin")
        self.pb.set_property("video-sink", glbin)
        self.pb.set_property("flags", FLAGS)
        tempo = gst.ElementFactory.make("scaletempo")
        if tempo:  # speed changes keep the pitch
            self.pb.set_property("audio-filter", tempo)
        bus = self.pb.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_bus)

        self.picture = Gtk.Picture(paintable=self.sink.get_property("paintable"), content_fit=Gtk.ContentFit.CONTAIN,
                                   can_shrink=True, hexpand=True, vexpand=True)
        self.art = self._make_art()
        self.stage = Gtk.Stack()
        self.stage.add_named(self.picture, "video")
        self.stage.add_named(self.art, "audio")
        self.set_child(self.stage)

        self.pip_note = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, valign=Gtk.Align.FILL,
                                halign=Gtk.Align.FILL, visible=False)
        self.pip_note.add_css_class("in-pip")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
                        vexpand=True)
        inner.append(Gtk.Label(label="Playing in picture-in-picture"))
        back = Gtk.Button(label="Bring it back", halign=Gtk.Align.CENTER)
        back.add_css_class("pill")
        back.connect("clicked", lambda *_: self.pip and self.pip.back())
        inner.append(back)
        self.pip_note.append(inner)
        self.add_overlay(self.pip_note)

        self.osd = Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=24, visible=False)
        self.osd.add_css_class("osd-label")
        self.add_overlay(self.osd)

        self.bar = self._make_bar()
        self.revealer = Gtk.Revealer(child=self.bar, valign=Gtk.Align.END, reveal_child=True,
                                     transition_type=Gtk.RevealerTransitionType.CROSSFADE)
        self.add_overlay(self.revealer)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda *_: self.wake())
        self.add_controller(motion)
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_click)
        self.picture.add_controller(click)
        art_click = Gtk.GestureClick()
        art_click.connect("pressed", lambda g, n, x, y: n == 1 and self.toggle())
        self.art.add_controller(art_click)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", lambda c, dx, dy: (self.set_volume(self.level + (0.05 if dy < 0 else -0.05), True), True)[1])
        self.stage.add_controller(scroll)

    # ---------- building ----------

    def _make_art(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        box.add_css_class("art")
        disc = Gtk.Label(label="♪")
        disc.add_css_class("disc")
        self.art_name = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=40)
        self.art_name.add_css_class("name")
        self.art_meta = Gtk.Label()
        self.art_meta.add_css_class("meta")
        for w in (disc, self.art_name, self.art_meta):
            box.append(w)
        return box

    def _make_bar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        bar.add_css_class("bar")
        self.seek = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, draw_value=False, hexpand=True)
        self.seek.add_css_class("seek")
        self.seek.set_range(0, 1)
        self.seek.connect("change-value", self._on_seek_drag)
        bar.append(self.seek)

        row = Gtk.Box(spacing=2)
        self.prev_btn = icon_button("media-skip-backward-symbolic", "Previous file in folder (PgUp)", lambda: self.owner.step_file(-1, "media"))
        self.play_btn = icon_button("media-playback-pause-symbolic", "Pause (Space)", self.toggle)
        self.next_btn = icon_button("media-skip-forward-symbolic", "Next file in folder (PgDn)", lambda: self.owner.step_file(1, "media"))
        self.mute_btn = icon_button("audio-volume-high-symbolic", "Mute (M)", self.toggle_mute)
        self.volume = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, draw_value=False, valign=Gtk.Align.CENTER,
                                tooltip_text="Volume (up to 200%)", width_request=96)
        self.volume.add_css_class("volume")
        self.volume.set_range(0, 2)
        self.volume.set_increments(0.05, 0.1)
        self.volume.add_mark(1.0, Gtk.PositionType.BOTTOM, None)
        self.volume.connect("change-value", lambda s, scroll, v: (self.set_volume(v, v > 1), True)[1])
        self.time = Gtk.Label(label="0:00 / --:--", margin_start=8)
        self.time.add_css_class("time")
        for w in (self.prev_btn, self.play_btn, self.next_btn, self.mute_btn, self.volume, self.time):
            row.append(w)
        row.append(Gtk.Box(hexpand=True))

        self.speed_btn = Gtk.MenuButton(label="1×", tooltip_text="Playback speed ([ and ])", valign=Gtk.Align.CENTER)
        self.speed_btn.add_css_class("flat")
        self.speed_btn.set_popover(self._menu(self._speed_items))
        # A text label: subtitle icons are missing or unclear in many icon themes.
        self.sub_btn = Gtk.MenuButton(label="CC", tooltip_text="Subtitles (C)", valign=Gtk.Align.CENTER)
        self.sub_btn.add_css_class("flat")
        self.sub_btn.set_popover(self._menu(self._sub_items))
        self.audio_btn = Gtk.MenuButton(icon_name="audio-x-generic-symbolic", tooltip_text="Audio track", valign=Gtk.Align.CENTER,
                                        visible=False)
        self.audio_btn.add_css_class("flat")
        self.audio_btn.set_popover(self._menu(self._audio_items))
        self.loop_btn = icon_button("media-playlist-repeat-symbolic", "Repeat (L)", self.toggle_loop)
        self.pip_btn = icon_button("view-paged-symbolic", "Picture in picture (P)", self.enter_pip)
        self.full_btn = icon_button("view-fullscreen-symbolic", "Fullscreen (F)", self.toggle_fullscreen)
        for w in (self.speed_btn, self.sub_btn, self.audio_btn, self.loop_btn, self.pip_btn, self.full_btn):
            row.append(w)
        bar.append(row)
        return bar

    def _menu(self, items_fn):
        """A popover menu whose rows come from items_fn() each time it opens."""
        pop = Gtk.Popover(has_arrow=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6,
                      margin_start=6, margin_end=6)
        # Natural width too: otherwise the scroller is as narrow as it can be and every label is "…".
        pop.set_child(Gtk.ScrolledWindow(child=box, propagate_natural_height=True, propagate_natural_width=True,
                                         max_content_height=420, hscrollbar_policy=Gtk.PolicyType.NEVER))

        def fill(*_):
            while box.get_first_child():
                box.remove(box.get_first_child())
            for it in items_fn():
                if "header" in it:
                    lbl = Gtk.Label(label=it["header"], xalign=0, margin_top=6, margin_start=8)
                    lbl.add_css_class("caption-heading")
                    lbl.add_css_class("dim-label")
                    box.append(lbl)
                    continue
                b = Gtk.Button()
                b.add_css_class("flat")
                row = Gtk.Box(spacing=8)
                row.append(Gtk.Image(icon_name="object-select-symbolic", opacity=1 if it.get("on") else 0))
                row.append(Gtk.Label(label=it["label"], xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=8,
                                     max_width_chars=40))
                b.set_child(row)

                def picked(_b, it=it):
                    if not it.get("keep"):
                        pop.popdown()
                    it["pick"]()
                    if it.get("keep"):
                        fill()
                b.connect("clicked", picked)
                box.append(b)
            self.wake()
        pop.connect("show", fill)
        return pop

    # ---------- loading ----------

    def play_file(self, path: Path, audio_only: bool):
        self.stop()
        self.path = path
        self.audio_only = audio_only
        self.duration = None
        self.sub_files = []
        self.sub_choice = None
        self.rate = 1.0
        self.speed_btn.set_label("1×")
        settings = self.owner.app.settings
        self.sub_delay = settings.get("subdelay", {}).get(self._key(), 0.0)
        self.pb.set_property("text-offset", int(self.sub_delay * 1e9))
        self.stage.set_visible_child_name("audio" if audio_only else "video")
        self.art_name.set_label(path.stem)
        self.art_meta.set_label(f"{path.suffix[1:].upper()} · {_human(path.stat().st_size)}")
        for w in (self.sub_btn, self.pip_btn):
            w.set_visible(not audio_only)
        self.audio_btn.set_visible(False)
        self.pb.set_property("flags", FLAGS)  # subtitles start off
        self.pb.set_property("suburi", None)
        self.pb.set_property("uri", path.as_uri())
        self.set_volume(settings.get("volume", 1.0))
        resume = settings.get("positions", {}).get(self._key())
        self.pending_seek = resume if resume else None
        self.pb.set_state(Gst.State.PLAYING)
        if resume:
            self.flash(f"Resumed at {fmt_time(resume)} · press 0 to start over", 3000)
        if not self.tick:
            self.tick = GLib.timeout_add(250, self._on_tick)
        self.wake()

    def stop(self):
        if self.path and self.duration:
            self._save_position(force=True)
        self.pb.set_state(Gst.State.NULL)
        if self.tick:
            GLib.source_remove(self.tick)
            self.tick = 0
        if self.pip:
            self.pip.destroy_quietly()
            self.pip = None
        self.pip_note.set_visible(False)
        self.picture.set_paintable(self.sink.get_property("paintable"))

    def _key(self):
        try:
            return f"{self.path.name}:{self.path.stat().st_size}"
        except OSError:
            return str(self.path)

    # ---------- GStreamer ----------

    def _on_bus(self, bus, msg):
        t = msg.type
        if t == Gst.MessageType.EOS:
            self._save_position(clear=True)
            if self.loop:
                self.seek_to(0)
            elif not self.pip:
                self.owner.step_file(1, "media")
        elif t == Gst.MessageType.ERROR:
            err, _debug = msg.parse_error()
            self.stop()
            self.owner.player_failed(self.path, err.message)
        elif t == Gst.MessageType.ASYNC_DONE:
            ok, dur = self.pb.query_duration(Gst.Format.TIME)
            self.duration = dur / Gst.SECOND if ok and dur > 0 else None
            if self.pending_seek is not None:
                pos, self.pending_seek = self.pending_seek, None
                if self.duration and pos < self.duration - 5:
                    self.seek_to(pos)
            self._sync_tracks()
            self._sync_play()
        elif t == Gst.MessageType.STATE_CHANGED and msg.src == self.pb:
            self._sync_play()
        elif t == Gst.MessageType.STREAM_START:
            self._sync_tracks()

    def _sync_tracks(self):
        n_video = self.pb.get_property("n-video")
        self.stage.set_visible_child_name("video" if n_video and not self.audio_only else "audio")
        if n_video and self.pip is None:
            self._report_size()
        self.audio_btn.set_visible(self.pb.get_property("n-audio") > 1)
        if self.sub_choice is None and not self.audio_only and self.pb.get_property("n-text") is not None:
            self._restore_sub_language()

    def _report_size(self):
        pad = self.pb.emit("get-video-pad", 0)
        caps = pad.get_current_caps() if pad else None
        if caps:
            s = caps.get_structure(0)
            ok_w, w = s.get_int("width")
            ok_h, h = s.get_int("height")
            if ok_w and ok_h and h:
                self.video_aspect = w / h

    def _on_tick(self):
        if self.scrubbing:
            return True
        ok, pos = self.pb.query_position(Gst.Format.TIME)
        if not ok:
            return True
        pos /= Gst.SECOND
        if not self.duration:
            okd, dur = self.pb.query_duration(Gst.Format.TIME)
            self.duration = dur / Gst.SECOND if okd and dur > 0 else None
        if self.duration:
            self.seek.set_range(0, self.duration)
            self.seek.set_value(pos)
            if self.pip:
                self.pip.sync(pos, self.duration)
        self.time.set_label(f"{fmt_time(pos)} / {fmt_time(self.duration)}")
        self.position = pos
        self._save_position()
        return True

    def _save_position(self, force=False, clear=False):
        now = time.time()
        if not (force or clear) and now - self.save_t < 3:
            return
        self.save_t = now
        if not self.duration or self.duration < 120:
            return
        pos = getattr(self, "position", 0)
        positions = self.owner.app.settings.setdefault("positions", {})
        positions.pop(self._key(), None)
        if not clear and 10 < pos < self.duration - 20:
            positions[self._key()] = round(pos, 1)
        while len(positions) > POSITIONS_MAX:
            positions.pop(next(iter(positions)))
        self.owner.app.save()

    def playing(self):
        return self.pb.get_state(0)[1] == Gst.State.PLAYING or self.pb.get_state(0)[2] == Gst.State.PLAYING

    def toggle(self):
        self.pb.set_state(Gst.State.PAUSED if self.playing() else Gst.State.PLAYING)
        self.wake()

    def play(self):
        self.pb.set_state(Gst.State.PLAYING)

    def pause(self):
        self.pb.set_state(Gst.State.PAUSED)

    def _sync_play(self):
        playing = self.playing()
        icon = "media-playback-pause-symbolic" if playing else "media-playback-start-symbolic"
        self.play_btn.set_icon_name(icon)
        self.play_btn.set_tooltip_text("Pause (Space)" if playing else "Play (Space)")
        if self.pip:
            self.pip.sync_play(playing)
        self.wake()

    def seek_to(self, t, accurate=True):
        t = max(0.0, min(t, (self.duration or t) - 0.05))
        flags = Gst.SeekFlags.FLUSH | (Gst.SeekFlags.ACCURATE if accurate else Gst.SeekFlags.KEY_UNIT | Gst.SeekFlags.SNAP_NEAREST)
        self.pb.seek(self.rate, Gst.Format.TIME, flags, Gst.SeekType.SET, int(t * Gst.SECOND), Gst.SeekType.NONE, -1)
        self.position = t

    def skip(self, s):
        self.seek_to(getattr(self, "position", 0) + s)
        self.flash(f"{'+' if s > 0 else '−'}{abs(s)} s")

    def _on_seek_drag(self, scale, scroll, value):
        # Fast keyframe seeks while dragging, one exact seek once it settles.
        self.scrubbing += 1
        self.time.set_label(f"{fmt_time(value)} / {fmt_time(self.duration)}")
        self.seek_to(value, accurate=False)
        if self.seek_timer:
            GLib.source_remove(self.seek_timer)

        def settle():
            self.seek_timer = 0
            self.scrubbing = 0
            self.seek_to(value)
            return False
        self.seek_timer = GLib.timeout_add(220, settle)
        return False

    # ---------- volume, speed, loop ----------

    def set_volume(self, v, show=False):
        """0–2: playbin's software volume goes past 100% on its own."""
        self.level = round(min(2.0, max(0.0, v)), 2)
        self.muted = False if show else self.muted
        self.pb.set_property("volume", self.level)
        self.pb.set_property("mute", self.muted)
        self.volume.set_value(self.level)
        (self.volume.add_css_class if self.level > 1 else self.volume.remove_css_class)("boost")
        self._sync_mute_icon()
        self.owner.app.settings["volume"] = self.level
        self.owner.app.save_later()
        if show:
            self.flash(f"Volume {round(self.level * 100)}%")

    def toggle_mute(self):
        self.muted = not self.muted
        self.pb.set_property("mute", self.muted)
        self._sync_mute_icon()
        self.flash("Muted" if self.muted else f"Volume {round(self.level * 100)}%")

    def _sync_mute_icon(self):
        if self.muted or self.level == 0:
            icon = "audio-volume-muted-symbolic"
        else:
            icon = "audio-volume-high-symbolic" if self.level >= 0.66 else "audio-volume-medium-symbolic" if self.level >= 0.33 \
                else "audio-volume-low-symbolic"
        self.mute_btn.set_icon_name(icon)

    def set_speed(self, r):
        self.rate = r
        self.speed_btn.set_label(f"{r:g}×")
        self.seek_to(getattr(self, "position", 0))
        self.flash(f"{r:g}×")

    def step_speed(self, d):
        i = SPEEDS.index(self.rate) if self.rate in SPEEDS else 3
        self.set_speed(SPEEDS[max(0, min(len(SPEEDS) - 1, i + d))])

    def _speed_items(self):
        return [{"label": "Normal" if r == 1 else f"{r:g}×", "on": self.rate == r, "pick": lambda r=r: self.set_speed(r)}
                for r in SPEEDS]

    def toggle_loop(self):
        self.loop = not self.loop
        (self.loop_btn.add_css_class if self.loop else self.loop_btn.remove_css_class)("on")
        self.flash("Repeat on" if self.loop else "Repeat off")

    def frame_step(self, forward):
        if self.playing():
            return
        if forward:
            self.pb.send_event(Gst.Event.new_step(Gst.Format.BUFFERS, 1, 1.0, True, False))
        else:
            self.seek_to(getattr(self, "position", 0) - 1 / 24)

    # ---------- audio tracks ----------

    def _audio_items(self):
        items = []
        cur = self.pb.get_property("current-audio")
        for i in range(self.pb.get_property("n-audio")):
            tags = self.pb.emit("get-audio-tags", i)
            items.append({"label": _track_label(tags, f"Track {i + 1}"), "on": i == cur,
                          "pick": lambda i=i: self.pb.set_property("current-audio", i)})
        return items

    # ---------- subtitles ----------

    def _embedded_subs(self):
        """(index, label, language) of the text streams that are in the file itself."""
        subs = []
        n = self.pb.get_property("n-text") or 0
        external = 1 if self.pb.get_property("suburi") else 0
        for i in range(n - external):
            tags = self.pb.emit("get-text-tags", i)
            lang = tags.get_string(Gst.TAG_LANGUAGE_CODE)[1] if tags and tags.get_string(Gst.TAG_LANGUAGE_CODE)[0] else ""
            subs.append((i, _track_label(tags, f"Track {i + 1}"), lang or ""))
        return subs

    def _file_subs(self):
        seen, files = set(), []
        for p in media.external_files(self.path) + self.sub_files:
            if p not in seen:
                seen.add(p)
                files.append(p)
        return files

    def _sub_items(self):
        choice = self.sub_choice
        items = [{"label": "Off", "on": choice is None, "pick": lambda: self.show_sub(None)}]
        for i, label, _lang in self._embedded_subs():
            items.append({"label": label, "on": choice == ("embedded", i), "pick": lambda i=i: self.show_sub(("embedded", i))})
        for p in self._file_subs():
            items.append({"label": p.name, "on": choice == ("file", p), "pick": lambda p=p: self.show_sub(("file", p))})
        items.append({"label": "Load subtitle file…", "pick": self.owner.choose_subtitle})
        if choice is not None:
            d = self.sub_delay
            items += [
                {"header": f"Timing · {'in sync' if not d else f'{d:+.1f} s'}"},
                {"label": "Show earlier  (Z)", "keep": True, "pick": lambda: self.set_delay(self.sub_delay - 0.1)},
                {"label": "Show later  (X)", "keep": True, "pick": lambda: self.set_delay(self.sub_delay + 0.1)},
            ]
            if d:
                items.append({"label": "Reset timing", "keep": True, "pick": lambda: self.set_delay(0)})
        return items

    def show_sub(self, choice, quiet=False):
        flags = self.pb.get_property("flags")
        if choice is None:
            self.pb.set_property("flags", flags & ~FLAG_TEXT)
            self.sub_choice = None
            self.sub_btn.remove_css_class("on")
            self.owner.app.settings["sublang"] = "off"
            if not quiet:
                self.flash("Subtitles off")
            return
        kind, what = choice
        if kind == "file":
            uri = what.as_uri()
            if self.pb.get_property("suburi") != uri:
                # A new subtitle file needs the pipeline restarted; pick up where we were.
                self.pending_seek = getattr(self, "position", 0)
                was_playing = self.playing()
                self.pb.set_state(Gst.State.READY)
                self.pb.set_property("suburi", uri)
                self.pb.set_property("flags", flags | FLAG_TEXT)
                self.pb.set_state(Gst.State.PLAYING if was_playing else Gst.State.PAUSED)
            else:
                self.pb.set_property("flags", flags | FLAG_TEXT)
            GLib.timeout_add(400, self._select_last_text)
            label = what.name
            self.owner.app.settings["sublang"] = what.stem[len(self.path.stem):].strip(".").split(".")[0] or "file"
        else:
            self.pb.set_property("flags", flags | FLAG_TEXT)
            self.pb.set_property("current-text", what)
            embedded = {i: (label, lang) for i, label, lang in self._embedded_subs()}
            label, lang = embedded.get(what, (f"Track {what + 1}", ""))
            self.owner.app.settings["sublang"] = lang or label
        self.sub_choice = choice
        self.sub_btn.add_css_class("on")
        self.owner.app.save_later()
        if not quiet:
            self.flash(label)

    def _select_last_text(self):
        n = self.pb.get_property("n-text") or 0
        if n and self.sub_choice and self.sub_choice[0] == "file":
            self.pb.set_property("current-text", n - 1)
        return False

    def _restore_sub_language(self):
        want = self.owner.app.settings.get("sublang")
        if not want or want == "off":
            return
        for i, label, lang in self._embedded_subs():
            if want in (lang, label):
                self.show_sub(("embedded", i), quiet=True)
                return

    def cycle_subs(self):
        options = [None] + [("embedded", i) for i, _l, _g in self._embedded_subs()] + [("file", p) for p in self._file_subs()]
        if len(options) == 1:
            self.flash("No subtitles found · load one from the subtitles menu")
            return
        i = options.index(self.sub_choice) if self.sub_choice in options else 0
        self.show_sub(options[(i + 1) % len(options)])

    def load_subtitle(self, path: Path):
        path = path.resolve()
        if path not in self.sub_files:
            self.sub_files.append(path)
        self.show_sub(("file", path))

    def set_delay(self, d):
        if self.sub_choice is None:
            self.flash("Turn subtitles on first (C)")
            return
        self.sub_delay = round(d, 1)
        self.pb.set_property("text-offset", int(self.sub_delay * 1e9))
        delays = self.owner.app.settings.setdefault("subdelay", {})
        if self.sub_delay:
            delays[self._key()] = self.sub_delay
        else:
            delays.pop(self._key(), None)
        self.owner.app.save_later()
        d = self.sub_delay
        self.flash(f"Subtitles {'later' if d > 0 else 'earlier'} by {abs(d):.1f} s" if d else "Subtitle timing reset")

    # ---------- chrome: OSD, idle, fullscreen, keys ----------

    def flash(self, text, ms=900):
        self.osd.set_label(text)
        self.osd.set_visible(True)
        if self.osd_timer:
            GLib.source_remove(self.osd_timer)

        def hide():
            self.osd_timer = 0
            self.osd.set_visible(False)
            return False
        self.osd_timer = GLib.timeout_add(ms, hide)

    def wake(self):
        self.revealer.set_reveal_child(True)
        self.set_cursor(None)
        if self.idle_timer:
            GLib.source_remove(self.idle_timer)
            self.idle_timer = 0
        if self.playing() and not self.audio_only:
            self.idle_timer = GLib.timeout_add(2500, self._go_idle)

    def _go_idle(self):
        self.idle_timer = 0
        menus_open = any(b.get_popover().get_visible() for b in (self.speed_btn, self.sub_btn, self.audio_btn))
        if not menus_open and self.playing():
            self.revealer.set_reveal_child(False)
            self.set_cursor(Gdk.Cursor.new_from_name("none"))
        return False

    def _on_click(self, gesture, n, x, y):
        if gesture.get_current_button() != 1:
            return
        self.toggle()
        if n == 2:  # the first click already toggled; undo it and go fullscreen
            self.toggle()
            self.toggle_fullscreen()

    def toggle_fullscreen(self):
        w = self.owner
        w.unfullscreen() if w.is_fullscreen() else w.fullscreen()

    def key(self, keyval, state):
        """Player shortcuts; returns True when the key was used."""
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        name = Gdk.keyval_name(Gdk.keyval_to_lower(keyval)) or ""
        pos = getattr(self, "position", 0)
        actions = {
            "space": self.toggle, "k": self.toggle,
            "Right": lambda: self.skip(30 if shift else 5), "Left": lambda: self.skip(-30 if shift else -5),
            "l": lambda: self.skip(10), "j": lambda: self.skip(-10),
            "Up": lambda: self.set_volume(self.level + 0.05, True), "Down": lambda: self.set_volume(self.level - 0.05, True),
            "m": self.toggle_mute, "f": self.toggle_fullscreen, "bracketleft": lambda: self.step_speed(-1),
            "bracketright": lambda: self.step_speed(1), "backslash": lambda: self.set_speed(1),
            "0": lambda: self.seek_to(0), "Page_Down": lambda: self.owner.step_file(1, "media"),
            "Page_Up": lambda: self.owner.step_file(-1, "media"),
            "comma": lambda: self.frame_step(False), "period": lambda: self.frame_step(True),
            "Escape": lambda: self.owner.is_fullscreen() and self.owner.unfullscreen(),
        }
        if not self.audio_only:
            actions.update({"c": self.cycle_subs, "p": self.enter_pip,
                            "z": lambda: self.set_delay(self.sub_delay - (1 if shift else 0.1)),
                            "x": lambda: self.set_delay(self.sub_delay + (1 if shift else 0.1))})
        if name in "123456789" and len(name) == 1 and self.duration:
            actions[name] = lambda: self.seek_to(self.duration * int(name) / 10)
        f = actions.get(name)
        if not f:
            return False
        f()
        self.wake()
        return True

    # ---------- picture-in-picture ----------

    def enter_pip(self):
        if self.pip or self.audio_only:
            return
        self.pip = NativePip(self)
        self.picture.set_paintable(None)
        self.pip_note.set_visible(True)
        self.pip.present()

    def pip_done(self, keep_playing):
        """The PiP window closed: show the video here again."""
        self.pip = None
        self.picture.set_paintable(self.sink.get_property("paintable"))
        self.pip_note.set_visible(False)
        if not keep_playing:
            self.pause()
        self.wake()


class NativePip(Adw.Window):
    """Borderless, draggable picture-in-picture window showing the player's own video."""

    TITLE = "Picture in Picture — Lix View"
    EDGE = 10

    def __init__(self, player: Player):
        aspect = getattr(player, "video_aspect", 16 / 9) or 16 / 9
        w, h = (480, max(120, round(480 / aspect))) if aspect >= 1 else (max(120, round(300 * aspect)), 300)
        super().__init__(application=player.owner.app, title=self.TITLE, default_width=w, default_height=h, decorated=False)
        self.player, self.aspect = player, aspect
        self.keep_playing = True
        self.closing_quietly = False
        self.resize_from = None
        self.last_size = None
        overlay = Gtk.Overlay()
        overlay.add_css_class("lix-player")
        self.picture = Gtk.Picture(paintable=player.sink.get_property("paintable"), content_fit=Gtk.ContentFit.CONTAIN,
                                   can_shrink=True, hexpand=True, vexpand=True)
        overlay.set_child(self.picture)

        top = Gtk.Box(valign=Gtk.Align.START)
        top.add_css_class("pip-top")
        top.append(icon_button("view-restore-symbolic", "Back to the main window", self.back))
        top.append(Gtk.Box(hexpand=True))
        top.append(icon_button("window-close-symbolic", "Close", self.stop))
        self.play_btn = Gtk.Button(icon_name="media-playback-pause-symbolic", halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.play_btn.add_css_class("pip-play")
        self.play_btn.connect("clicked", lambda *_: player.toggle())
        bottom = Gtk.Box(valign=Gtk.Align.END)
        bottom.add_css_class("pip-bar")
        self.seek = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, draw_value=False, hexpand=True)
        self.seek.add_css_class("seek")
        self.seek.set_range(0, 1)
        self.seek.connect("change-value", lambda s, scroll, v: player._on_seek_drag(s, scroll, v))
        bottom.append(self.seek)
        self.controls = [top, self.play_btn, bottom]
        for w_ in self.controls:
            overlay.add_overlay(w_)
        self.set_content(overlay)
        self.overlay = overlay

        press = Gtk.GestureClick(button=1)
        press.connect("pressed", self._on_press)
        overlay.add_controller(press)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("enter", lambda *_: self._show_controls(True))
        motion.connect("leave", lambda *_: self._show_controls(False))
        overlay.add_controller(motion)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda c, kv, code, st: player.key(kv, st))
        self.add_controller(keys)
        self.connect("close-request", self._on_close)
        self._show_controls(False)
        self.sync_play(player.playing())
        GLib.timeout_add(400, lambda: player.owner.keep_above(self.TITLE) and False)

    def _edge_at(self, x, y):
        w, h = self.get_width(), self.get_height()
        return (("n" if y < self.EDGE else "s" if y > h - self.EDGE else "") +
                ("w" if x < self.EDGE else "e" if x > w - self.EDGE else ""))

    EDGES = {"n": "NORTH", "s": "SOUTH", "e": "EAST", "w": "WEST", "ne": "NORTH_EAST", "nw": "NORTH_WEST",
             "se": "SOUTH_EAST", "sw": "SOUTH_WEST"}
    CURSORS = {"n": "ns-resize", "s": "ns-resize", "e": "ew-resize", "w": "ew-resize", "ne": "nesw-resize",
               "sw": "nesw-resize", "nw": "nwse-resize", "se": "nwse-resize"}

    def _on_motion(self, ctl, x, y):
        edge = self._edge_at(x, y)
        self.overlay.set_cursor(Gdk.Cursor.new_from_name(self.CURSORS[edge]) if edge else None)
        self._show_controls(True)

    def _on_press(self, gesture, n, x, y):
        hit = self.overlay.pick(x, y, Gtk.PickFlags.DEFAULT)
        if hit and (hit.get_ancestor(Gtk.Button) or hit.get_ancestor(Gtk.Scale)):
            return  # a control
        surface = self.get_surface()
        device, when = gesture.get_current_event_device(), gesture.get_current_event_time()
        edge = self._edge_at(x, y)
        if edge:
            self.resize_from = (edge, self.get_width(), self.get_height())
            surface.begin_resize(getattr(Gdk.SurfaceEdge, self.EDGES[edge]), device, 1, x, y, when)
            GLib.timeout_add(120, self._watch_resize)
        else:
            surface.begin_move(device, 1, x, y, when)

    def _watch_resize(self):
        """Wayland can't lock the aspect ratio mid-drag; snap to the video's shape once it settles."""
        if not self.resize_from:
            return False
        size = (self.get_width(), self.get_height())
        if size != self.last_size:
            self.last_size = size
            return True
        edge, w0, h0 = self.resize_from
        self.resize_from = self.last_size = None
        w, h = size
        by_height = edge in ("n", "s") or (len(edge) == 2 and abs(h - h0) / max(1, h0) > abs(w - w0) / max(1, w0))
        if by_height:
            h = max(90, h)
            w = round(h * self.aspect)
        else:
            w = max(160, w)
            h = round(w / self.aspect)
        if (w, h) != size:
            self.set_default_size(w, h)
        return False

    def _show_controls(self, on):
        for w in self.controls:
            w.set_opacity(1 if on else 0)
            w.set_can_target(on)

    def sync(self, pos, duration):
        self.seek.set_range(0, duration)
        self.seek.set_value(pos)

    def sync_play(self, playing):
        self.play_btn.set_icon_name("media-playback-pause-symbolic" if playing else "media-playback-start-symbolic")

    def back(self):
        self.keep_playing = True
        self.close()

    def stop(self):
        self.keep_playing = False
        self.close()

    def destroy_quietly(self):
        self.closing_quietly = True
        self.close()

    def _on_close(self, *_):
        self.picture.set_paintable(None)
        if not self.closing_quietly:
            self.player.pip_done(self.keep_playing)
        return False


def _track_label(tags, fallback):
    if not tags:
        return fallback
    ok, lang = tags.get_string(Gst.TAG_LANGUAGE_CODE)
    ok_t, title = tags.get_string(Gst.TAG_TITLE)
    name = media.language_name(lang) if ok and lang else ""
    parts = [p for p in (name, title if ok_t and title != name else "") if p]
    return " · ".join(parts) or fallback


def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
