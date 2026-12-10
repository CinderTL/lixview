#!/usr/bin/env bash
# Copy the pinned browser libraries from tools/node_modules into lixview/web/vendor.
# Run `npm ci --ignore-scripts` in tools/ first.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
nm="$here/node_modules"
out="$here/../lixview/web/vendor"
rm -rf "$out"
mkdir -p "$out/pdfjs"

cp "$nm/pdfjs-dist/build/pdf.min.mjs" "$nm/pdfjs-dist/build/pdf.worker.min.mjs" "$out/pdfjs/"
cp -r "$nm/pdfjs-dist/cmaps" "$nm/pdfjs-dist/standard_fonts" "$nm/pdfjs-dist/iccs" "$out/pdfjs/"
mkdir -p "$out/pdfjs/wasm"
cp "$nm"/pdfjs-dist/wasm/*.wasm "$nm"/pdfjs-dist/wasm/*_fallback.js "$out/pdfjs/wasm/"
cp "$nm/marked/lib/marked.umd.js" "$out/marked.js"
cp "$nm/@highlightjs/cdn-assets/highlight.min.js" "$out/highlight.js"
# epub.js is rebuilt from source with xmldom stubbed out (see xmldom-stub.js).
"$nm/.bin/esbuild" "$here/epub-entry.js" --bundle --minify --format=iife --target=safari16 \
  --alias:@xmldom/xmldom="$here/xmldom-stub.js" --legal-comments=none --log-level=warning --outfile="$out/epub.js"
cp "$nm/jszip/dist/jszip.min.js" "$out/jszip.js"
cp "$nm/docx-preview/dist/docx-preview.min.js" "$out/docx-preview.js"
cp "$nm/ag-psd/dist/bundle.js" "$out/ag-psd.js"
cp "$nm/pptx-preview/dist/pptx-preview.umd.js" "$out/pptx-preview.js"
cp "$nm/dompurify/dist/purify.min.js" "$out/purify.js"
cp "$nm/xlsx/dist/xlsx.full.min.js" "$out/xlsx.js"
du -sh "$out"
