<p align="center"><img src="packaging/icons/hicolor/128x128/apps/io.github.lixview.LixView.png" width="96" alt="Lix View icon"></p>

<h1 align="center">Lix View</h1>

<p align="center">A small, all-in-one document viewer for Linux, with a dark mode made for reading.</p>

<p align="center"><a href="https://patreon.com/cw/LixTools">♥ Support me on Patreon</a></p>

---

Lix View opens almost any file in one minimal window and renders it properly:
Markdown shows real headings instead of `###`, spreadsheets show as grids, slides
show as slides. The whole package is about 2.6 MB because it uses the GTK and
WebKit libraries already on your system.

## What it opens

| Kind | Formats |
|---|---|
| Documents | PDF, DOCX, DOC, ODT, RTF |
| Books | EPUB (paged, remembers your position) |
| Spreadsheets | XLSX, XLS, ODS, CSV, TSV |
| Slides | PPTX, PPT, ODP |
| Design | PSD, AI (PDF-compatible) |
| Images | PNG, JPEG, GIF, WebP, SVG, AVIF, BMP, ICO, TIFF, HEIC and more |
| Text | Markdown, source code (highlighted), JSON, Jupyter notebooks, HTML, plain text |
| Audio & video | MP4, MKV (incl. HEVC 10-bit), WebM, MOV, AVI, MP3, FLAC, OGG, WAV, M4A and more |
| Other | Fonts, ZIP/TAR listings, hex view for anything else |

Audio and video play in a native player that decodes on the GPU when it can
(NVIDIA NVDEC and other GStreamer hardware decoders), so a film takes a fraction
of the CPU a browser-based player would. It has its own controls: subtitles (embedded MKV tracks,
.srt/.vtt/.ass files next to the video, or any subtitle file you load or drop on
the window), subtitle timing you can nudge with Z and X, volume up to 200%, audio
track choice, speed 0.25×–3×, repeat, a borderless picture-in-picture window you
can drag and resize (kept on top on KDE Plasma), fullscreen, resume where you
left off, and auto-play of the next file in the folder. Images open as a
gallery of their folder with a slideshow (Space) and fullscreen (F).

The home screen lists recently opened files and folders. Open a folder (or press
F9) to browse it in a sidebar, and step through its files with Alt+Left/Right.

PowerPoint and older Office formats are converted with LibreOffice for an exact
layout when it is installed. Without it, `.pptx` falls back to an approximate
in-app renderer.

## Install

Download the `.deb` from [Releases](https://github.com/CinderTL/lixview/releases), then:

```bash
sudo apt update && sudo apt upgrade
sudo apt install ./lixview_1.6.1_all.deb
```

Run the upgrade first. `apt install` fetches missing dependencies, but it does
not update ones you already have, and older GStreamer and WebKitGTK builds have
known security holes. Needs Ubuntu 24.04+ or Debian 13+. See
[install instructions.txt](install%20instructions.txt) for shortcuts and extras.

## Dependencies

"Minimum" is what Lix View needs to run. "Recommended" is the latest security
build on Ubuntu 26.04 as of December 2026. On other distributions, use your
distribution's latest security update, no older than the upstream version
listed.

| Package | Role | Minimum | Recommended (Ubuntu 26.04) | Upstream security floor |
|---|---|---|---|---|
| `python3` | runs the app | 3.10 | 3.14.3-0ubuntu2 | |
| `python3-gi` | GTK bindings | 3.42 | 3.56.2-1 | |
| `gir1.2-gtk-4.0` | window toolkit | 4.12 | 4.22.4+ds-0ubuntu0.2 | |
| `gir1.2-adw-1` | GNOME widgets | 1.5 (1.8 for the shortcuts window) | 1.9.1-0ubuntu0.2 | |
| `gir1.2-webkit-6.0` | renders documents | 2.44 | 2.52.6-0ubuntu0.26.04.2 | 2.52.6 ([WSA-2026-0005](https://webkitgtk.org/security/WSA-2026-0005.html)) |
| `gstreamer1.0-plugins-base` | media playback | 1.22 | 1.28.2-1ubuntu0.5 | |
| `gstreamer1.0-plugins-good` | MKV, MP4, WebM, MP3, FLAC | 1.22 | 1.28.2-2ubuntu0.7 | 1.28.5 ([SA-2026-0065](https://gstreamer.freedesktop.org/security/sa-2026-0065.html)) |
| `gstreamer1.0-plugins-bad` | HEVC, AV1, more containers | 1.22 | 1.28.2-1ubuntu1.3 | |
| `gstreamer1.0-libav` | H.264, AAC, AC-3/E-AC-3 and other codecs | 1.22 | 1.28.2-1 | |
| `gstreamer1.0-gl` | video output | 1.22 | 1.28.2-1ubuntu0.5 | |
| `gstreamer1.0-gtk4` | native video player (GPU decoding) | 0.11 | 0.14.4-1ubuntu1 | |
| `gir1.2-gst-plugins-base-1.0` | GStreamer from Python | 1.22 | 1.28.2-1ubuntu0.5 | |
| `libreoffice-impress-nogui` (optional) | exact PowerPoint, .doc, .odt, .rtf | 7.x | 26.2.7.3-0ubuntu0.26.04.1 | |
| `libreoffice-writer-nogui` (optional) | same | 7.x | 26.2.7.3-0ubuntu0.26.04.1 | |

The first five are required and installed with the `.deb`. The GStreamer
packages are recommended (apt installs them by default unless you turned
recommends off). Without `gstreamer1.0-gtk4`, videos play in the older
built-in web player, which decodes on the CPU and uses more memory. LibreOffice is optional:

```bash
sudo apt install libreoffice-impress-nogui libreoffice-writer-nogui
```

To see what you have:

```bash
apt-cache policy gir1.2-webkit-6.0 gstreamer1.0-plugins-good gstreamer1.0-libav
```

## Build from source

```bash
cd tools && npm ci --ignore-scripts && cd ..
tools/vendor.sh              # refresh bundled JS libraries (already committed)
python3 lixview/app.py FILE  # run without installing
packaging/build-deb.sh       # writes dist/lixview_<version>_all.deb
```

## How it works

- `lixview/app.py`: GTK4/libadwaita window. It serves the viewer and the opened
  file to WebKit through a private `lix://` scheme, and handles LibreOffice
  conversion, exotic image decoding and archive listings. Audio and video are
  streamed over a loopback-only HTTP socket with a random per-file token,
  because WebKit's GStreamer player can't read custom URL schemes.
- `lixview/media.py`: a small Matroska reader. Embedded subtitles stall WebKit's
  player, so the media server hides those tracks from it and the viewer gets
  them as WebVTT instead.
- `lixview/web/`: the viewer page with one renderer per format, plus pinned
  third-party libraries in `vendor/` (pdf.js, epub.js, docx-preview, SheetJS,
  ag-psd, marked, DOMPurify, highlight.js, pptx-preview).

Documents are treated as untrusted. The page runs under a strict Content Security
Policy with no inline scripts and nothing loaded from the network. HTML files
render in a sandboxed frame with scripts off, and Markdown is sanitized.

## Security notes

- epub.js is rebuilt from source without `@xmldom/xmldom` 0.7.x, which is
  affected by several 2026 advisories (for example GHSA-c7q8-3ch8-vqpv). The
  stub in `tools/xmldom-stub.js` points it at WebKit's own parser.
- `pptx-preview` bundles `echarts` 5.6.0 (GHSA-fgmj-fm8m-jvvx, moderate) and
  `uuid` 10.0.0 (GHSA-w5hq-g745-h8pq, moderate). It only runs for `.pptx` files
  when LibreOffice is not installed.

## License

MIT for Lix View itself. Bundled libraries keep their own licenses; see
`packaging/copyright`.
