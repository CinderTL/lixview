// Stand-in for @xmldom/xmldom when bundling epub.js. epub.js only falls back to
// xmldom when the browser lacks DOMParser/XMLSerializer, which WebKit never does,
// so the vulnerable parser is left out of the build entirely.
export const DOMParser = globalThis.DOMParser;
export const XMLSerializer = globalThis.XMLSerializer;
