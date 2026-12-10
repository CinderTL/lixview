// Build entry for vendor/epub.js: exposes the ePub() factory as a browser global.
import ePub from "epubjs/src/epub";
globalThis.ePub = ePub;
