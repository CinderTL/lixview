#!/usr/bin/env bash
# Build dist/lixview_<version>_all.deb from the source tree.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
version="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$root/lixview/app.py")"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
pkg="$stage/lixview_${version}_all"

install -d -m 755 "$pkg"
install -d "$pkg/DEBIAN" "$pkg/usr/bin" "$pkg/usr/share/lixview" "$pkg/usr/share/applications" \
  "$pkg/usr/share/icons" "$pkg/usr/share/doc/lixview"
cp -r "$root/lixview" "$pkg/usr/share/lixview/"
find "$pkg/usr/share/lixview" -name '__pycache__' -prune -exec rm -rf {} +

cat > "$pkg/usr/bin/lixview" <<'SH'
#!/bin/sh
exec /usr/bin/python3 /usr/share/lixview/lixview/app.py "$@"
SH
chmod 755 "$pkg/usr/bin/lixview"
install -m 644 "$root/packaging/io.github.lixview.LixView.desktop" "$pkg/usr/share/applications/"
cp -r "$root/packaging/icons/hicolor" "$pkg/usr/share/icons/"
install -m 644 "$root/packaging/copyright" "$pkg/usr/share/doc/lixview/copyright"
find "$pkg/usr" -type d -exec chmod 755 {} + && find "$pkg/usr/share" -type f -exec chmod 644 {} +

size="$(du -sk "$pkg/usr" | cut -f1)"
cat > "$pkg/DEBIAN/control" <<CTL
Package: lixview
Version: $version
Section: utils
Priority: optional
Architecture: all
Installed-Size: $size
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), gir1.2-webkit-6.0
Recommends: gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-libav, gstreamer1.0-gl, gstreamer1.0-gtk4, gir1.2-gst-plugins-base-1.0
Suggests: libreoffice-impress-nogui | libreoffice-impress, libreoffice-writer-nogui | libreoffice-writer
Maintainer: LixTools
Homepage: https://patreon.com/cw/LixTools
Description: small all-in-one document viewer
 Lix View opens PDF, EPUB, Markdown, Word, Excel, PowerPoint, OpenDocument,
 Photoshop, Illustrator, images, source code, notebooks, fonts, archives and
 media in one minimal window with a comfortable dark mode.
 .
 PowerPoint and legacy Office files are shown with exact layout when
 LibreOffice is installed.
CTL

mkdir -p "$root/dist"
dpkg-deb --root-owner-group -Zxz --build "$pkg" "$root/dist/lixview_${version}_all.deb" >/dev/null
ls -lh "$root/dist/lixview_${version}_all.deb"
