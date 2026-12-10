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

The media player has its own controls: subtitles (embedded MKV tracks and
.srt/.vtt/.ass files next to the video), audio track choice, speed 0.25×–3×,
repeat, picture-in-picture (kept on top on KDE Plasma), fullscreen, resume where
you left off, and auto-play of the next file in the folder. Images open as a
gallery of their folder with a slideshow (Space) and fullscreen (F).

The home screen lists recently opened files and folders. Open a folder (or press
F9) to browse it in a sidebar, and step through its files with Alt+Left/Right.

PowerPoint and older Office formats are converted with LibreOffice for an exact
layout when it is installed. Without it, `.pptx` falls back to an approximate
in-app renderer.

## Install

Download the `.deb` from [Releases](https://github.com/CinderTL/lixview/releases), then:

```bash
sudo apt install ./lixview_1.3.0_all.deb
```

Needs Ubuntu 24.04+ or Debian 13+ (GTK 4, libadwaita, WebKitGTK 6.0). See
[install instructions.txt](install%20instructions.txt) for optional extras and
shortcuts.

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
