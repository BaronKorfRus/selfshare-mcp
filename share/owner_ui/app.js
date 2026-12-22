"use strict";
// Lucide icons, see LICENSES.txt
const icons = {
  video: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="2" y="4" width="20" height="16" rx="4"/><path d="M10 9v6l5-3z"/></svg>',
  bell: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 10a7 7 0 0 1 14 0c0 5 2 5 2 7H3c0-2 2-2 2-7M10 20q2 3 4 0"/></svg>',
  "link-2":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-link-2"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M9 17H7A5 5 0 0 1 7 7h2" />\n  <path d="M15 7h2a5 5 0 1 1 0 10h-2" />\n  <line x1="8" x2="16" y1="12" y2="12" />\n</svg>\n',
  layers:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-layers"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z" />\n  <path d="M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12" />\n  <path d="M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17" />\n</svg>\n',
  "chart-no-axes-combined":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-chart-no-axes-combined"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M12 16v5" />\n  <path d="M16 14.639V21" />\n  <path d="M20 10.656V21" />\n  <path d="m22 3-8.646 8.646a.5.5 0 0 1-.708 0L9.354 8.354a.5.5 0 0 0-.707 0L2 15" />\n  <path d="M4 18.463V21" />\n  <path d="M8 14.656V21" />\n</svg>\n',
  "clock-3":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-clock-3"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <circle cx="12" cy="12" r="10" />\n  <path d="M12 6v6h4" />\n</svg>\n',
  "monitor-smartphone":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-monitor-smartphone"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M10 14v4" />\n  <path d="M18 5a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h7" />\n  <path d="M7 18h4" />\n  <rect x="15" y="9" width="7" height="12" rx="2" />\n</svg>\n',
  "hard-drive":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-hard-drive"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M10 16h.01" />\n  <path d="M2.212 11.577a2 2 0 0 0-.212.896V18a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-5.527a2 2 0 0 0-.212-.896L18.55 5.11A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />\n  <path d="M21.946 12.013H2.054" />\n  <path d="M6 16h.01" />\n</svg>\n',
  "log-out":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-log-out"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m16 17 5-5-5-5" />\n  <path d="M21 12H9" />\n  <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />\n</svg>\n',
  search:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-search"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m21 21-4.34-4.34" />\n  <circle cx="11" cy="11" r="8" />\n</svg>\n',
  list: '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-list"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M3 5h.01" />\n  <path d="M3 12h.01" />\n  <path d="M3 19h.01" />\n  <path d="M8 5h13" />\n  <path d="M8 12h13" />\n  <path d="M8 19h13" />\n</svg>\n',
  "layout-grid":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-layout-grid"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <rect width="7" height="7" x="3" y="3" rx="1" />\n  <rect width="7" height="7" x="14" y="3" rx="1" />\n  <rect width="7" height="7" x="14" y="14" rx="1" />\n  <rect width="7" height="7" x="3" y="14" rx="1" />\n</svg>\n',
  eye: '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-eye"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" />\n  <circle cx="12" cy="12" r="3" />\n</svg>\n',
  link: '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-link"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m11 6 1.5-1.5a5 5 0 0 1 8.415 3.51A5 5 0 0 1 19.5 11.5L18 13" />\n  <path d="m13 18-1.5 1.5a5 5 0 0 1-8.415-3.51A5 5 0 0 1 4.5 12.5L6 11" />\n  <path d="m9 15 6-6" />\n</svg>\n',
  copy: '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-copy"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />\n  <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />\n</svg>\n',
  "chart-no-axes-column":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-chart-no-axes-column"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M5 21v-6" />\n  <path d="M12 21V3" />\n  <path d="M19 21V9" />\n</svg>\n',
  ellipsis:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-ellipsis"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <circle cx="12" cy="12" r="1" />\n  <circle cx="19" cy="12" r="1" />\n  <circle cx="5" cy="12" r="1" />\n</svg>\n',
  "arrow-up":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-arrow-up"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m5 12 7-7 7 7" />\n  <path d="M12 19V5" />\n</svg>\n',
  "arrow-down":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-arrow-down"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M12 5v14" />\n  <path d="m19 12-7 7-7-7" />\n</svg>\n',
  "arrow-up-down":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-arrow-up-down"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m21 16-4 4-4-4" />\n  <path d="M17 20V4" />\n  <path d="m3 8 4-4 4 4" />\n  <path d="M7 4v16" />\n</svg>\n',
  "chevron-right":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-chevron-right"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m9 18 6-6-6-6" />\n</svg>\n',
  "chevron-left":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-chevron-left"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m15 18-6-6 6-6" />\n</svg>\n',
  activity:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-activity"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" />\n</svg>\n',
  "trending-up":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-trending-up"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M16 7h6v6" />\n  <path d="m22 7-8.5 8.5-5-5L2 17" />\n</svg>\n',
  x: '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-x"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M18 6 6 18" />\n  <path d="m6 6 12 12" />\n</svg>\n',
  plus: '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-plus"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M5 12h14" />\n  <path d="M12 5v14" />\n</svg>\n',
  "refresh-cw":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-refresh-cw"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" />\n  <path d="M21 3v5h-5" />\n  <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" />\n  <path d="M8 16H3v5" />\n</svg>\n',
  unlink:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-unlink"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="m11 6 1.5-1.5a5 5 0 0 1 8.415 3.51A5 5 0 0 1 19.5 11.5L18 13" />\n  <path d="m13 18-1.5 1.5a5 5 0 0 1-8.415-3.51A5 5 0 0 1 4.5 12.5L6 11" />\n  <path d="M17 20v2" />\n  <path d="M2 7h2" />\n  <path d="M20 17h2" />\n  <path d="M7 2v2" />\n</svg>\n',
  "external-link":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-external-link"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M15 3h6v6" />\n  <path d="M10 14 21 3" />\n  <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />\n</svg>\n',
  "trash-2":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-trash-2"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M10 11v6" />\n  <path d="M14 11v6" />\n  <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" />\n  <path d="M3 6h18" />\n  <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />\n</svg>\n',
  upload:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-upload"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M12 3v12" />\n  <path d="m17 8-5-5-5 5" />\n  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />\n</svg>\n',
  globe:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-globe"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <circle cx="12" cy="12" r="10" />\n  <path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" />\n  <path d="M2 12h20" />\n</svg>\n',
  "file-text":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-file-text"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />\n  <path d="M14 2v5a1 1 0 0 0 1 1h5" />\n  <path d="M10 9H8" />\n  <path d="M16 13H8" />\n  <path d="M16 17H8" />\n</svg>\n',
  presentation:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-presentation"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M2 3h20" />\n  <path d="M21 3v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3" />\n  <path d="m7 21 5-5 5 5" />\n</svg>\n',
  sheet:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-sheet"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <rect width="18" height="18" x="3" y="3" rx="2" ry="2" />\n  <line x1="3" x2="21" y1="9" y2="9" />\n  <line x1="3" x2="21" y1="15" y2="15" />\n  <line x1="9" x2="9" y1="9" y2="21" />\n  <line x1="15" x2="15" y1="9" y2="21" />\n</svg>\n',
  "folder-archive":
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-folder-archive"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <circle cx="15" cy="19" r="2" />\n  <path d="M20.9 19.8A2 2 0 0 0 22 18V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h5.1" />\n  <path d="M15 11v-1" />\n  <path d="M15 17v-2" />\n</svg>\n',
  image:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-image"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <rect width="18" height="18" x="3" y="3" rx="2" ry="2" />\n  <circle cx="9" cy="9" r="2" />\n  <path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" />\n</svg>\n',
  file: '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-file"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />\n  <path d="M14 2v5a1 1 0 0 0 1 1h5" />\n</svg>\n',
  check:
    '<!-- @license lucide-static v1.93.0 - ISC -->\n<svg\n  class="icon lucide lucide-check"\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n  stroke="currentColor"\n  stroke-width="2"\n  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n  <path d="M20 6 9 17l-5-5" />\n</svg>\n',
};
const $ = (selector) => document.querySelector(selector);
const main = $("main"),
  drawer = $("#drawer"),
  modal = $("#modal");
const escapeHTML = (value) =>
  String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
const I = (n) => icons[n] || "";
// Button commands use local indices only. Escape catalog text before passing markup.
function btn(icon, markup, command, cls = "", hint = "") {
  return `<button data-command="${command}" class="${cls}" ${hint ? `title="${hint}" aria-label="${hint}"` : ""}>${I(icon)}${markup}</button>`;
}
const types = {
  "Мини-сайт": ["globe", "#527cfa", /\.html?$/i],
  PDF: ["file-text", "#e16958", /\.pdf$/i],
  Презентация: ["presentation", "#a277ea", /\.(pptx?|key|odp)$/i],
  Таблица: ["sheet", "#16a77d", /\.(xlsx?|csv|ods)$/i],
  Архив: ["folder-archive", "#d69235", /\.(zip|rar|gz|7z|tar)$/i],
  Изображение: ["image", "#d55892", /\.(png|jpe?g|gif|webp|svg|avif)$/i],
  Файл: ["file", "#66758d", /.*/],
};
const type = (d) =>
  `<span class="type" style="--t:${types[d.type][1]}">${I(types[d.type][0])}</span>`;
const states = ["Все", "Активна", "Истекает", "Закрыта", "Истекла"],
  filters = ["Все", "Активные", "Истекают", "Закрытые", "Истёкшие"];
const pill = (d) => `<span class="pill s${d.s}">${states[d.s]}</span>`;
const plural = (v, one, few, many) =>
  v +
  " " +
  (v % 100 >= 11 && v % 100 <= 14
    ? many
    : v % 10 === 1
      ? one
      : v % 10 >= 2 && v % 10 <= 4
        ? few
        : many);
const visits = (v) => plural(v, "вход", "входа", "входов");
const nlinks = (d) =>
  d.active.length
    ? plural(d.active.length, "ссылка", "ссылки", "ссылок")
    : "Нет активных ссылок";
const timeZone = "Europe/Moscow";
const dateTime = new Intl.DateTimeFormat("ru-RU", {
  timeZone,
  dateStyle: "short",
  timeStyle: "short",
}).format;
const timestamp = (value) => dateTime(new Date(value));
const dayMonth = new Intl.DateTimeFormat("ru-RU", {
  timeZone,
  day: "numeric",
  month: "short",
});
const shortDate = (value) => dayMonth.format(new Date(value)).replace(".", "");
const dayKey = new Intl.DateTimeFormat("sv-SE", { timeZone }).format;
const fullDate = new Intl.DateTimeFormat("ru-RU", {
  timeZone,
  day: "numeric",
  month: "short",
  year: "numeric",
});
function dateRange(n) {
  return fullDate.formatRange(day(0, n), now);
}
const DAY = 86400000;
function bytes(value) {
  const unit = Math.max(
    0,
    Math.min(3, Math.floor(Math.log(value || 1) / Math.log(1024))),
  );
  return (
    (value / 1024 ** unit).toLocaleString("ru", { maximumFractionDigits: 2 }) +
    " " +
    ["Б", "КБ", "МБ", "ГБ"][unit]
  );
}
const totals = (arr) => arr.reduce((a, b) => a + b, 0);
let data = [],
  quota,
  pending,
  tracking,
  now,
  used,
  currentSession;
function preferredView() {
  try {
    return localStorage.getItem("share-view") === "tiles";
  } catch {
    return false;
  }
}
let publicView = false, videoEnabled = false, videoView = location.hash === "#video";
let overview = location.hash === "#stats",
  tiles = location.hash === "#tiles" || (location.hash !== "#list" && preferredView()),
  query = "",
  filter = 0,
  page = 0,
  oldest = false;
let days = 30,
  spanDays = 30,
  formatFilter = "",
  order = "visits",
  reverse = false;
let busy = false,
  timer;
async function api(path, body) {
  const form = body instanceof FormData;
  const options = body
    ? {
        method: "POST",
        headers: {
          "X-Share-Owner": "1",
          ...(!form && { "Content-Type": "application/json" }),
        },
        body: form ? body : JSON.stringify(body),
      }
    : {};
  let response;
  try {
    response = await fetch("./api/" + path, { cache: "no-store", ...options });
  } catch {
    throw Error(
      "Нет связи с сервером. Проверьте состояние публикаций перед повтором.",
    );
  }
  const result = await response.json().catch(() => null);
  if (response.status === 401) {
    modal.close();
    drawer.close();
    data = [];
    main.innerHTML =
      '<p class="empty">Сеанс завершён. Запросите новую ссылку через MCP.</p>';
  }
  if (!response.ok || !result)
    throw Error(
      result?.error || "Не удалось выполнить запрос. Обновите страницу.",
    );
  return result;
}
async function load() {
  const catalog = await api("catalog");
  publicView = catalog.public_view === true;
  videoEnabled = catalog.video_enabled === true;
  videoView &&= videoEnabled;
  now = Date.now();
  tracking = catalog.tracking_since;
  quota = catalog.quota;
  pending = catalog.pending;
  used = totals(catalog.publications.map((d) => d.size));
  data = catalog.publications.map((d, index) => {
    const active = d.links.filter((l) => l.state === "active");
    const until = active.length
      ? Math.min(...active.map((l) => Date.parse(l.active_until)))
      : 0;
    return {
      ...d,
      index,
      active,
      until,
      name: escapeHTML(d.title),
      type: Object.keys(types).find((k) => types[k][2].test(d.main_file)),
      s:
        d.state === "closed"
          ? 3
          : d.state === "expired"
            ? 4
            : until <= now + 7 * DAY
              ? 2
              : 1,
      v: totals(d.links.map((l) => l.visits)),
    };
  });
  if (!data.some((d) => d.type === formatFilter)) formatFilter = "";
  render();
}
const matches = (d, i) => !i || d.s === i || (i === 1 && d.s === 2);
const count = (i) => data.filter((d) => matches(d, i)).length;
function metric(icon, title, value, color) {
  return `<div class="metric"><div class="sub"><span style="color:${color}">${I(icon)}</span>${title}</div><b>${value}</b></div>`;
}
function publications() {
  return `<div class="between top video-top"><h1>Публикации</h1><div class="video-row">${viewSwitch()}${btn("upload", "Загрузить", "publish", "primary")}</div></div>
 <div class="metrics">${metric("link", "Активные", count(1), "#17ae86")}${metric("clock-3", "Истекают за 7 дн.", count(2), "#ee9d34")}${metric("unlink", "Закрытые", count(3), "#69748a")}${metric("hard-drive", "Объём файлов", bytes(used), "#315ff3")}</div>
 ${pending ? `<p class="notice">Папок в очереди на удаление · ${pending}</p>` : ""}
 <div class="between tools"><div class="tabs">${filters.map((v, i) => btn("", v, "filter " + i, filter === i ? "on" : "")).join("")}</div>
 <label class="search">${I("search")}<input type="search" aria-label="Поиск" placeholder="Найти публикацию" value="${escapeHTML(query)}"></label></div>
 <div id="results"></div>`;
}
function render() {
  main.innerHTML = `<div class="shell"><aside class="side"><div class="brand"><span class="logo">${I("link-2")}</span>Share${btn("bell", '<span id="unread" aria-live="polite"></span>', "requests", "bell", "Запросы на продление")}</div>
 <nav class="nav"><label>КАБИНЕТ</label>${btn("layers", "Публикации <i>" + data.length + "</i>", "filter 0", overview || videoView ? "" : "on", "Публикации")}${btn("chart-no-axes-combined", "Статистика", "stats", overview ? "on" : "")}${btn("clock-3", "Истекают <i>" + count(2) + "</i>", "filter 2", "", "Истекают за 7 дней")}${videoEnabled ? btn("video", "Видео", "video", videoView ? "on" : "") : ""}<label>ДОСТУП</label>${btn("monitor-smartphone", "Устройства", "devices", "", "Устройства")}</nav>
 <div class="storage"><div class="flex">${I("hard-drive")}Хранилище</div><div class="track"><div style="width:${Math.min(100, (100 * used) / (quota || 1))}%"></div></div>${bytes(used)}${quota ? " из " + bytes(quota) : ""}</div>
 ${btn("log-out", "Выйти", "exit", "profile")}</aside>
 <section class="desk">${videoView ? videoPage() : overview ? dashboard() : publications()}</section></div>`;
  if (videoView) refreshVideos();
  else if (!overview) results();
  updateBadge();
}
function preferredLink(d) {
  return d.links.indexOf(d.active.find((l) => l.available) || d.active[0]);
}
function actions(d) {
  const one = d.active.length === 1 && d.active[0].available;
  const view = d.active.length
    ? btn("external-link", "", "open " + d.index + " " + preferredLink(d), "", "Открыть без учёта в статистике")
    : "";
  const copy = d.active.some((l) => l.available)
    ? btn("copy", "", one ? "copy " + d.index + " " + preferredLink(d) : "details " + d.index, "line", one ? "Скопировать ссылку" : "Выбрать ссылку")
    : "";
  return `<div class="actions">${view}${copy}${btn("ellipsis", "", "details " + d.index, "", "Управление публикацией")}</div>`;
}
const selected = new Set();
function syncSelection() {
  const boxes = main.querySelectorAll(".pick input");
  const all = $("#select-page");
  if (!all) return;
  for (const box of boxes) box.checked = selected.has(data[box.value].id);
  all.checked = selected.size === boxes.length;
  all.indeterminate = selected.size > 0 && !all.checked;
  $("#selection").innerHTML = selected.size
    ? `<strong>Выбрано · ${selected.size}</strong>${btn("x", "", "clear", "", "Снять выделение")}${btn("trash-2", "Удалить", "remove", "danger")}`
    : "";
}
function publication(d) {
  const pick = `<label class="pick"><input type="checkbox" value="${d.index}" aria-label="Выбрать «${d.name}»"></label>`;
  const open = "details " + d.index;
  const until = d.until
    ? (d.active.length > 1 ? "Ближайший срок · " : "До ") + shortDate(d.until)
    : "—";
  const size = bytes(d.size);
  const missing = d.active.filter((l) => !l.available).length;
  const warning = missing
    ? `<small class="address-warning">Адрес недоступен для копирования${d.active.length > 1 ? ` · ${missing} из ${d.active.length}` : ""}</small>`
    : "";
  const sub = `${d.type} · ${nlinks(d)}`;
  if (tiles)
    return `<article class="tile">${pick}${btn("", `<img loading="lazy" src="./api/preview/${encodeURIComponent(d.id)}" alt=""><span class="tag">${I(types[d.type][0])}${d.type}</span>`, open, "cover", d.name)}
 <div class="below"><div class="between">${btn("", d.name, open, "name")}${pill(d)}</div><p class="sub">${nlinks(d)} · ${until} · ${size}${warning}</p><div class="between base">${btn("chart-no-axes-column", visits(d.v), open)}${actions(d)}</div></div></article>`;
  return `<div class="row">${pick}${btn("", type(d) + `<span class="grow"><span class="row-title">${d.name}</span><small>${sub}</small><small class="mobile">${until} · ${size} · ${visits(d.v)}</small>${warning}</span>`, open, "name")}
 <div>${pill(d)}</div><div class="date">${until}${d.s === 2 ? `<small class="s2">Осталось ${Math.max(1, Math.ceil((d.until - now) / DAY))} дн.</small>` : ""}</div><span class="size">${size}</span>${btn("eye", d.v, open, "qty", "Входы · " + d.v)}${actions(d)}</div>`;
}
function results() {
  const all = data
    .filter(
      (d) =>
        matches(d, filter) &&
        d.title.toLowerCase().includes(query.trim().toLowerCase()),
    )
    .sort(
      (a, b) =>
        (oldest ? 1 : -1) *
        (Date.parse(a.created_at) - Date.parse(b.created_at)),
    );
  const pages = Math.ceil(all.length / 24);
  page = Math.max(0, Math.min(page, pages - 1));
  const visible = all.slice(page * 24, page * 24 + 24);
  for (const id of selected)
    if (!visible.some((d) => d.id === id)) selected.delete(id);
  const items = visible.map(publication).join("");
  $("#results").innerHTML =
    `<div class="between sub sorter"><span>Найдено · ${all.length}</span>${btn(oldest ? "arrow-up" : "arrow-down", oldest ? "Сначала старые" : "Сначала новые", "sort")}</div>` +
    (items ? `<div class="selection-bar"><label><input id="select-page" type="checkbox">Все на странице</label><div id="selection" aria-live="polite"></div></div>` : "") +
    (!items
      ? '<div class="empty">Публикаций нет</div>'
      : tiles
        ? `<div class="previews">${items}</div>`
        : `<div class="table"><div class="row"><span>Публикация</span><span>Статус</span><span>Срок доступа</span><span>Размер</span><span>Входы</span><span style="text-align:right">Действия</span></div>${items}</div>`) +
    (pages > 1
      ? `<div class="between pager">${page ? btn("chevron-left", "Назад", "page " + (page - 1)) : "<span></span>"}${page + 1} / ${pages}${page + 1 < pages ? btn("chevron-right", "Далее", "page " + (page + 1)) : ""}</div>`
      : "");
  syncSelection();
}

const times = (n, fn) => Array.from({ length: n }, (_, i) => fn(i)).join("");
const trackedDays = (requested) =>
  Math.min(
    requested,
    Math.max(1, 1 + (Date.parse(dayKey(now)) - Date.parse(tracking)) / DAY),
  );
const day = (i, n) => now - (n - i - 1) * DAY;
const shortDay = (i, n) => shortDate(day(i, n));
const seriesFor = (d, n) =>
  Array.from({ length: n }, (_, i) => d.daily[dayKey(day(i, n))] || 0);
function trend(vals, gradient = "azure") {
  let n = vals.length,
    m = Math.ceil(Math.max(4, ...vals) / 4) * 4,
    peak = vals.indexOf(Math.max(...vals));
  const x = (i) => 34 + 564 * (n === 1 ? 0.5 : i / (n - 1)),
    y = (v) => 176 - (155 * v) / m;
  let path = vals
    .map((v, i) => {
      if (!i) return "M" + x(0) + " " + y(v);
      let mid = (x(i) + x(i - 1)) / 2;
      return `C${mid} ${y(vals[i - 1])} ${mid} ${y(v)} ${x(i)} ${y(v)}`;
    })
    .join(" ");
  return `<svg class="graph" viewBox="0 0 628 214"><defs><linearGradient id="${gradient}" x1="0" x2="0" y2="1"><stop stop-color="#315ff3" stop-opacity=".24"/><stop offset="1" stop-color="#315ff3" stop-opacity=".015"/></linearGradient></defs>${times(5, (i) => `<text x="0" y="${180 - i * 38.75}">${(m * i) / 4}</text><path d="M34 ${176 - i * 38.75}H598" stroke="#e1e6f0" stroke-dasharray="4 4"/>`)}<path d="${path}V176H34Z" fill="url(#${gradient})"/><path d="${path}" fill="none" stroke="#315ff3" stroke-width="2.7"/><circle cx="${x(peak)}" cy="${y(vals[peak])}" r="5" fill="#315ff3" stroke="white" stroke-width="2"/>${times(n, (i) => `<g class="hot" data-hint="${shortDay(i, n)} · ${visits(vals[i])}"><rect x="${x(i) - 282 / Math.max(1, n - 1)}" y="0" width="${564 / Math.max(1, n - 1)}" height="180"/><circle cx="${x(i)}" cy="${y(vals[i])}" r="5" fill="#315ff3" stroke="white" stroke-width="2"/></g>`)}${times(
    Math.min(n, 5),
    (i) => {
      let j = n <= 5 ? i : Math.round((i * (n - 1)) / 4);
      return `<text x="${x(j)}" y="205" text-anchor="middle">${shortDay(j, n)}</text>`;
    },
  )}</svg>`;
}
function trackingNote(n, requested) {
  return n < requested
    ? `<p class="sub">Данные по дням доступны с ${shortDate(tracking)}. Более ранние входы учтены только в итогах за всё время.</p>`
    : "";
}
function dashboard() {
  const n = trackedDays(spanDays),
    ds = data.map((d) => {
      let series = seriesFor(d, n);
      return { ...d, series, total: totals(series), peak: Math.max(...series) };
    });
  const vals = Array.from({ length: n }, (_, i) =>
      totals(ds.map((d) => d.series[i])),
    ),
    v = totals(vals),
    peak = Math.max(...vals);
  const formats = Object.keys(types)
    .map((t, i) => ({
      t,
      c: types[t][1],
      qty: totals(ds.filter((d) => d.type === t).map((d) => d.total)),
    }))
    .filter((f) => ds.some((d) => d.type === f.t))
    .sort((a, b) => b.qty - a.qty);
  let cursor = 0;
  let gradient = formats
    .map((f) => {
      let a = cursor;
      cursor += (100 * f.qty) / (v || 1);
      return `${f.c} ${a}% ${cursor}%`;
    })
    .join(",");
  const kpi = (title, val, sub, ico, c) =>
    `<div class="kpi"><div class="flex sub"><span style="color:${c}">${I(ico)}</span>${title}</div><b>${val}</b><small>${sub}</small></div>`;
  const ranked = ds
    .filter((d) => !formatFilter || d.type === formatFilter)
    .sort(
      (a, b) =>
        (reverse ? -1 : 1) *
        (order === "visits"
          ? b.total - a.total
          : order === "peak"
            ? b.peak - a.peak
            : a.title.localeCompare(b.title, "ru")),
    );
  const head = (k, t) =>
    btn(
      order === k ? (reverse ? "arrow-up" : "arrow-down") : "arrow-up-down",
      t,
      `sorting ${k}`,
      order === k ? "chosen" : "",
    );
  return `<div class="analytics"><div class="between stathead"><div><h1>Статистика</h1><small>Все публикации &nbsp;·&nbsp; ${dateRange(n)} · МСК</small></div><div class="switch">${[7, 14, 30].map((k) => btn("", plural(k, "день", "дня", "дней"), `span ${k}`, spanDays === k ? "on" : "")).join("")}</div></div>
${trackingNote(n, spanDays)}<div class="kpis">${kpi("Всего входов", v, "По всем ссылкам", "eye", "#315ff3")}${kpi("В среднем за день", (v / n).toFixed(1).replace(".", ","), "За выбранный период", "activity", "#18a68f")}${kpi("Пик посещаемости", peak, peak ? shortDay(vals.indexOf(peak), n) : "Нет входов", "trending-up", "#9562e4")}${kpi("С входами", ds.filter((d) => d.total > 0).length + " из " + ds.length, "Публикации за период", "layers", "#e68b2a")}</div>
<div class="plots"><section class="pane leftplot"><div class="between"><h3>Входы по дням</h3><span id="dayInfo" class="hint">${plural(n, "день", "дня", "дней")}</span></div>${trend(vals)}</section>
<section class="pane"><h3>Входы по типу материала</h3><div class="splitplot"><div class="donut" style="background:${v ? "conic-gradient(" + gradient + ")" : "#e6e9f0"}"><div><b>${v}</b><small>всего</small></div></div><div class="legend">${formats.map((f) => `<button data-command="scope ${f.t}" class="${formatFilter === f.t ? "selected" : ""}" title="Фильтр таблицы · ${f.t}"><span style="background:${f.c}"></span>${f.t}<b>${f.qty}</b></button>`).join("")}</div></div></section></div>
<section class="pane ranking"><div class="between"><h3>По публикациям <span class="sub">${ranked.length}</span></h3><select aria-label="Тип материала" id="format"><option value="">Все типы</option>${formats.map((f) => `<option ${f.t === formatFilter ? "selected" : ""}>${f.t}</option>`).join("")}</select></div>
<div class="rank headings">${head("name", "Публикация")}<span>Динамика</span>${head("visits", "Входы")}<span>Доля входов</span>${head("peak", "Пик за день")}<span></span></div>
${ranked.map((d) => `<button class="rank result" data-command="drill ${d.index}"> <span class="name">${type(d)}<span>${d.name}<small>${d.type} · ${states[d.s].toLowerCase()}</small></span></span><svg viewBox="0 0 110 30"><polyline points="${d.series.map((s, i) => [2 + (i * 106) / Math.max(1, n - 1), 27 - (24 * s) / (d.peak || 1)].join(",")).join(" ")}" fill="none" stroke="#537ef8" stroke-linejoin="round" stroke-width="1.8"/></svg><strong>${d.total}</strong><span class="ratio"><i><em style="width:${(100 * d.total) / (v || 1)}%"></em></i>${((100 * d.total) / (v || 1)).toFixed(1).replace(".", ",")}%</span><span class="high">${d.peak}</span>${I("chevron-right")}</button>`).join("") || '<div class="empty">Нет публикаций этого типа</div>'}</section>
</div>`;
}
function linkRow(d, l, i) {
  const args = " " + d.index + " " + i;
  const live = l.state === "active";
  return `<div class="between linkrow"><div class="grow"><strong>Ссылка №${i + 1}</strong>
 <small>${live ? "До " + timestamp(l.active_until) : l.state === "expired" ? "Истекла " + timestamp(l.active_until) : "Закрыта"}</small>
 <small>Хранение до ${timestamp(l.retention_until)}</small></div>
 <div class="stats"><div><strong>${l.visits}</strong><small>Входы</small></div><div><strong>${l.unique_visitors}</strong><small>Браузеры</small></div></div>
 ${
   live
     ? `<div class="actions">${l.available ? btn("copy", "Копировать", "copy" + args, "line") : "<small>Ссылка действует, но её адрес нельзя скопировать. Можно выпустить ещё одну.</small>"}
 ${btn("external-link", "", "open" + args, "", "Открыть без учёта в статистике")}${btn("refresh-cw", "", "rotate" + args, "", "Заменить ссылку")}${btn("unlink", "", "revoke" + args, "danger", "Отозвать ссылку")}</div>`
     : ""
 }</div>`;
}
function details(d) {
  const n = trackedDays(days),
    vals = seriesFor(d, n),
    total = totals(vals),
    peak = Math.max(...vals);
  drawer.innerHTML = `<div class="between topline"><span>${overview ? "Статистика" : "Публикации"} &nbsp; / &nbsp; Подробности</span>${btn("x", "", "close", "", "Закрыть")}</div>
 <div class="between"><div class="flex">${type(d)}<div><h2 id="publication">${d.name}</h2><div class="sub subline">${escapeHTML(d.main_file)} · ${bytes(d.size)}<small>Создано ${timestamp(d.created_at)} · МСК</small></div></div></div>${pill(d)}</div>
 ${d.active.length ? btn("external-link", "Открыть без учёта в статистике", "open " + d.index + " " + preferredLink(d), "line") : ""}
 <div class="chart"><div class="between period"><h3>Посещаемость</h3><div class="switch">${[7, 14, 30].map((k) => btn("", k + " дн.", "period " + d.index + " " + k, days === k ? "on" : "")).join("")}</div></div>
 <div class="values"><div><span class="sub">Входы</span><strong>${total}</strong></div><div><span class="sub">В среднем за день</span><strong>${(total / n).toFixed(1).replace(".", ",")}</strong></div><div><span class="sub">Пик${peak ? " · " + shortDay(vals.indexOf(peak), n) : ""}</span><strong>${peak}</strong></div></div>
 ${trend(vals, "publicationGradient")}<div class="gkey"><span class="dot"></span><span class="hint">Входы по дням · ${plural(n, "день", "дня", "дней")}</span></div></div>
 ${trackingNote(n, days)}<div class="between"><h3>Ссылки · ${d.links.length}</h3>${btn("plus", "Ещё ссылка", "issue " + d.index, "primary")}</div>
 <div class="linkbox">${
   d.links
     .map((l, i) => linkRow(d, l, i))
     .reverse()
     .join("") || '<p class="empty">Ссылок нет</p>'
 }</div>
 <div class="label">Входы и уникальные браузеры за всё время по каждой ссылке. Время московское.</div>
 <div class="foot">${d.active.length ? btn("upload", "Обновить файлы", "update " + d.index, "line") : ""}${btn("trash-2", "Удалить публикацию", "delete " + d.index, "danger")}</div>`;
  if (!drawer.open) {
    drawer.showModal();
    drawer.scrollTop = 0;
  }
}
function notify(text) {
  $(".toast")?.remove();
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.role = "status";
  toast.textContent = text;
  (modal.open ? modal : drawer.open ? drawer : document.body).append(toast);
  clearTimeout(timer);
  timer = setTimeout(() => toast.remove(), 3600);
}
let submit;
function popup(title, body, action, callback, danger = false) {
  submit = callback;
  modal.innerHTML = `<div class="between"><h2 id="heading">${title}</h2>${btn("x", "", "close", "", "Закрыть")}</div>${body}
 <div role="alert" class="danger"></div>
 ${callback ? `<div class="foot">${btn("", "Отмена", "close", "line")}${btn("", action, "submit", danger ? "confirm" : "primary")}</div>` : ""}`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
function payload(action, d, i) {
  return {
    action,
    bundle_id: d.id,
    link_id: d.links[i]?.id,
    request_id: crypto.randomUUID(),
  };
}
async function reveal(d, i) {
  const result = await api("action", payload("reveal", d, i));
  let url;
  try {
    url = new URL(result.url);
  } catch {
    throw Error("Недопустимый адрес ссылки.");
  }
  if (url.protocol !== "https:") throw Error("Недопустимый адрес ссылки.");
  try {
    await navigator.clipboard.writeText(url.href);
    notify("Ссылка скопирована");
  } catch {
    popup(
      "Копирование ссылки",
      '<p>Браузер ограничил доступ к буферу обмена. Скопируйте выделенный адрес вручную.</p><input readonly aria-label="Ссылка">',
    );
    $("#modal input").value = url.href;
    $("#modal input").select();
  }
}
async function refresh(d, message) {
  modal.close();
  drawer.close();
  try {
    await load();
  } catch {
    throw Error(message + ". Обновите страницу для получения свежих данных.");
  }
  await fetchInbox().catch(() => {});
  const updated = data.find((item) => item.id === d.id);
  if (updated) details(updated);
  notify(message);
}
function confirmAction(action, d, i) {
  const request = payload(action, d, i);
  const [title, description, label, message] = {
    issue: [
      "Ещё ссылка",
      "Новая ссылка будет действовать 30 суток. Остальные ссылки сохранят свои сроки.",
      "Выпустить",
      "Ссылка выпущена",
    ],
    rotate: [
      "Заменить ссылку №" + (i + 1),
      "Старая ссылка сразу закроется. Новая будет действовать 30 суток.",
      "Заменить",
      "Ссылка заменена",
    ],
    revoke: [
      "Отозвать ссылку №" + (i + 1),
      "Доступ по этой ссылке закроется сразу. В течение срока хранения можно выпустить новую.",
      "Отозвать",
      "Ссылка отозвана",
    ],
  }[action];
  popup(
    title,
    `<p><b>${d.name}</b></p><p>${description}</p>`,
    label,
    async () => {
      await api("action", request);
      await refresh(d, message);
    },
    action !== "issue",
  );
}
function confirmDeletion(items) {
  if (!items.length) return;
  const count = items.length;
  const links = totals(items.map((d) => d.links.length));
  const request = {
    action: "delete_many",
    bundle_ids: items.map((d) => d.id),
    request_id: crypto.randomUUID(),
    confirm: "delete",
  };
  popup(
    `Точно удалить ${count === 1 ? "публикацию" : plural(count, "публикацию", "публикации", "публикаций")}?`,
    `<ul class="deletion-list">${items.map((d) => `<li>${d.name}</li>`).join("")}</ul>
     <p>Все ссылки закроются сразу (всего ${links}). Файлы будут удалены без возможности восстановления.</p>`,
    "Да, удалить",
    async () => {
      await api("action", request);
      selected.clear();
      await refresh(items[0], count === 1 ? "Публикация удалена" : `Удалено публикаций · ${count}`);
    },
    true,
  );
}
function uploadFiles(d) {
  let requestId = crypto.randomUUID();
  popup(
    d ? "Обновить файлы" : "Новая публикация",
    (d ? `<p><b>${d.name}</b></p><p>Файлы будут полностью заменены по всем действующим ссылкам (${d.active.length}). Истории версий нет. Вернуть прежние файлы будет невозможно.</p>`
       : `<p>Ссылка на 30 дней. До 50 МБ после распаковки. Для мини-сайта выберите папку с index.html в корне.</p>
          <label>Название<input type="text" maxlength="200" id="publication-title" placeholder="Из имени файла или папки"></label>`) +
    `<label>Файл или архив .tar.gz<input type="file"></label><label>Папка мини-сайта<input type="file" webkitdirectory multiple></label>`,
    d ? "Заменить файлы" : "Опубликовать",
    async () => {
      const form = new FormData();
      if (d) form.append("bundle_id", d.id);
      form.append("request_id", requestId);
      const files = [...modal.querySelectorAll('input[type="file"]')].flatMap((field) =>
        Array.from(field.files),
      );
      if (!files.length) throw Error("Выберите файл или папку.");
      for (const file of files)
        form.append("files", file, file.webkitRelativePath || file.name);
      if (d) {
        await api("update", form);
        await refresh(d, "Файлы обновлены");
      } else {
        const name = files[0].webkitRelativePath.split("/")[0] || files[0].name;
        form.append("title", $("#publication-title").value.trim() || name.slice(0, 200));
        const result = await api("publish", form);
        await refresh({id: result.bundle_id}, "Публикация создана");
      }
    },
    Boolean(d),
  );
  const inputs = modal.querySelectorAll('input[type="file"]');
  inputs.forEach((field, i) =>
    field.addEventListener("change", () => {
      inputs[1 - i].value = "";
      requestId = crypto.randomUUID();
    }),
  );
}
let inbox = [], inboxVersion = 0, videoAlerts = 0;
function updateBadge() {
  const badge = $("#unread");
  if (!badge) return;
  const count = inbox.filter((r) => r.unread).length + videoAlerts;
  badge.textContent = count ? String(count) : "";
  badge.parentElement.setAttribute("aria-label", "Запросы на продление. Новых " + count);
}
async function fetchInbox() {
  const version = ++inboxVersion;
  const result = await api("requests");
  if (version !== inboxVersion) return;
  inbox = result.requests;
  videoAlerts = result.video_alerts || 0;
  updateBadge();
}
function pollInbox() {
  if (!busy && !document.hidden && !modal.open && $("#unread"))
    fetchInbox().catch(() => {
      if ($("#unread")) $("#unread").textContent = "!";
    });
}
function showInbox() {
  const rows = inbox.map((r, i) => {
    const d = data.find((item) => item.id === r.bundle_id);
    const number = d?.links.findIndex((link) => link.id === r.link_id) ?? -1;
    return `<section class="item renewal">
      <strong>${escapeHTML(r.title)}</strong>
      <small>${number >= 0 ? "Ссылка №" + (number + 1) + " · " : ""}${timestamp(r.last_seen)} МСК · ${plural(r.count, "запрос", "запроса", "запросов")}</small>
      <div class="actions">${btn("", "Открыть публикацию", "requested " + i, "line")}
      ${r.unread ? btn("", "Отметить прочитанным", "seen " + i) : "<small>Прочитано</small>"}</div>
    </section>`;
  }).join("");
  const alerts = videoAlerts
    ? `<section class="item"><strong>Видео · ${Number(videoAlerts)}</strong><p>Запросы доступа или загрузки, требующие проверки.</p>${btn("video", "Открыть видео", "video")}</section>`
    : "";
  popup("Запросы на продление", alerts + (rows
    ? `<p>Контакт получателя отправляется в Telegram. Чтобы выдать доступ, откройте публикацию и нажмите «Ещё ссылка».</p>${rows}`
    : alerts ? "" : "<p>Запросов на продление пока нет.</p>"));
}
let sessions = [];
async function devices() {
  const result = await api("sessions");
  sessions = result.sessions;
  currentSession = result.current;
  popup(
    "Устройства",
    `<p>Время московское. Сеанс действует 14 суток с момента входа.</p>
 ${sessions.map((s, i) => `<div class="item between"><div><strong>${escapeHTML(s.browser)}${s.id === currentSession ? " · Это устройство" : ""}</strong><small>Вход · ${timestamp(s.created_at)}</small><small>Активность · ${timestamp(s.last_seen_at)}</small><small>До ${timestamp(s.expires_at)}</small></div>${btn("", s.id === currentSession ? "Выйти" : "Завершить сеанс", "logout " + i, "line")}</div>`).join("")}
 ${btn("log-out", "Выйти везде", "all", "danger")}`,
  );
}
function logout(id) {
  popup(
    id === "all" ? "Выйти везде" : "Завершить сеанс",
    id === "all"
      ? "<p>Все сеансы завершатся, а неиспользованные приглашения перестанут действовать.</p>"
      : "<p>Для нового входа понадобится одноразовая ссылка.</p>",
    "Выйти",
    async () => {
      await api("logout", { id });
      if (id === "all" || id === currentSession) location.replace("./");
      else await devices();
    },
    true,
  );
}
function navigate() {
  history.replaceState(
    null,
    "",
    videoView ? "#video" : overview ? "#stats" : tiles ? "#tiles" : "#list",
  );
  render();
  window.scrollTo(0, 0);
}
async function run(command) {
  const [action, arg, extra] = command.split(" ");
  const i = Number(arg),
    j = Number(extra),
    d = data[i];
  if (action.startsWith("v-") && videoView) return videoAction(action, i, j);
  switch (action) {
    case "video":
      if (!videoEnabled) return;
      modal.close();
      selected.clear();
      videoView = true;
      overview = false;
      return navigate();
    case "stats":
      videoView = false;
      selected.clear();
      overview = true;
      return navigate();
    case "filter":
      videoView = false;
      selected.clear();
      overview = false;
      filter = i;
      page = 0;
      return navigate();
    case "tiles":
    case "list":
      tiles = action === "tiles";
      try {
        localStorage.setItem("share-view", action);
      } catch {
        // The current tab still works when storage is disabled.
      }
      return navigate();
    case "page":
      page = i;
      results();
      return window.scrollTo(0, 0);
    case "sort":
      oldest = !oldest;
      page = 0;
      return results();
    case "scope":
      formatFilter = arg === formatFilter ? "" : arg;
      return render();
    case "sorting":
      reverse = order === arg ? !reverse : false;
      order = arg;
      return render();
    case "span":
      spanDays = i;
      return render();
    case "period":
      days = j;
      return details(d);
    case "drill":
      days = spanDays;
      return details(d);
    case "details":
      return details(d);
    case "close":
      return (modal.open ? modal : drawer).close();
    case "requests":
      await fetchInbox();
      return showInbox();
    case "seen": {
      const r = inbox[i];
      await api("action", { action: "request_seen", id: r.id, count: String(r.count) });
      await fetchInbox();
      return showInbox();
    }
    case "requested": {
      const id = inbox[i].bundle_id;
      await load();
      const item = data.find((entry) => entry.id === id);
      if (!item) throw Error("Публикация больше недоступна.");
      modal.close();
      return details(item);
    }
    case "devices":
      return devices();
    case "exit":
      currentSession = (await api("sessions")).current;
      return logout(currentSession);
    case "all":
      return logout("all");
    case "logout":
      return logout(sessions[i].id);
    case "open": {
      const link = d.links[j];
      const id = encodeURIComponent(link.id);
      const target = publicView && link.available ? "./open/" + id : "./view/" + id + "/";
      return window.open(target, "_blank", "noopener,noreferrer");
    }
    case "copy":
      return reveal(d, j);
    case "publish":
      return uploadFiles();
    case "update":
      return uploadFiles(d);
    case "clear":
      selected.clear();
      return syncSelection();
    case "remove":
      return confirmDeletion(data.filter((item) => selected.has(item.id)));
    case "delete":
      return confirmDeletion([d]);
    case "issue":
    case "rotate":
    case "revoke":
      return confirmAction(action, d, j);
    case "submit":
      return submit();
  }
}
document.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-command]");
  if (!button || busy) return;
  busy = true;
  button.disabled = true;
  document.body.setAttribute("aria-busy", "true");
  try {
    await run(button.dataset.command);
  } catch (error) {
    if (modal.open) $('#modal [role="alert"]').textContent = error.message;
    else notify(error.message);
  } finally {
    busy = false;
    button.disabled = false;
    document.body.removeAttribute("aria-busy");
  }
});
for (const dialog of [modal, drawer]) {
  dialog.addEventListener("cancel", (e) => {
    if (busy) e.preventDefault();
  });
  dialog.addEventListener("click", (e) => {
    if (busy || e.target !== dialog) return;
    const r = dialog.getBoundingClientRect();
    if (
      e.clientX < r.left ||
      e.clientX > r.right ||
      e.clientY < r.top ||
      e.clientY > r.bottom
    )
      dialog.close();
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    dialog.replaceChildren();
    if (dialog === modal) submit = null;
  });
}
main.addEventListener("input", (e) => {
  if (e.target.type === "search") {
    selected.clear();
    query = e.target.value;
    page = 0;
    results();
  }
});
main.addEventListener("change", (e) => {
  if (e.target.id === "select-page" || e.target.matches(".pick input")) {
    const boxes = e.target.id === "select-page" ? main.querySelectorAll(".pick input") : [e.target];
    for (const box of boxes) {
      const id = data[box.value].id;
      if (e.target.checked) selected.add(id);
      else selected.delete(id);
    }
    return syncSelection();
  }
  if (e.target.id === "format") {
    formatFilter = e.target.value;
    render();
  }
});
document.addEventListener("pointerover", (e) => {
  const point = e.target.closest(".hot");
  if (point)
    point.closest(".chart,.leftplot").querySelector(".hint").textContent =
      point.dataset.hint;
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
document.addEventListener("visibilitychange", pollInbox);
setInterval(pollInbox, 60000);
load().then(pollInbox).catch((error) => {
  main.innerHTML = '<p class="empty">' + escapeHTML(error.message) + "</p>";
});
let videos = [],
  videoRevision = 0,
  transfer = null;
const videoAPI = (action, params = {}) => api("video", { action, ...params });
const videoStates = {
  accepted: "Принято",
  uploading: "Передача",
  processing: "Обработка",
  ready: "Готово",
  error: "Ошибка",
  review: "Нужна сверка",
  cancelled: "Отменено",
};
const videoSize = (value) => (value == null ? "нет данных" : bytes(value));
function durationLabel(value) {
  const seconds = Math.floor(value || 0);
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}
function viewSwitch() {
  return `<div class="switch">${btn("list", '<span class="txt">Список</span>', "list", tiles ? "" : "on", "Список")}${btn("layout-grid", '<span class="txt">Плитки</span>', "tiles", tiles ? "on" : "", "Плитки")}</div>`;
}
function videoPage() {
  return `<div class="between top video-top"><h1>Видео</h1><div class="video-row">${viewSwitch()}<div id="upload-control"></div></div></div><div id="transfer" role="status"></div><section id="videos"><p>Загрузка…</p></section>`;
}
async function refreshVideos() {
  const version = ++videoRevision;
  try {
    const result = await videoAPI("list");
    if (version !== videoRevision || !$("#videos")) return;
    const u = result.usage;
    videos = result.videos;
    $("#upload-control").innerHTML = result.browser_upload
      ? btn("arrow-up", "Загрузить видео", "v-upload", "primary")
      : "Загрузка выключена";
    $("#videos").innerHTML =
      `<div class="metrics">${metric("video", "Ролики", Number(u.count), "#315ff3")}${metric("clock-3", "Длительность", durationLabel(u.duration), "#17ae86")}${metric("hard-drive", "Оригиналы", videoSize(u.size), "#315ff3")}${metric("layers", "Версии", videoSize(u.versions_size), "#315ff3")}</div>
 <div class="video-row"><p class="sub">Kinescope · Оценка по готовым роликам, включая снятые с публикации. Хранится до удаления владельцем.</p>${btn("", "Обновить", "v-refresh", "line")}</div>
 ${videos.length ? `<div class="${tiles ? "previews video-tiles" : ""}">${videos.map(videoCard).join("")}</div>` : '<p class="empty">Пока нет видео</p>'}`;
    transferStatus();
  } catch (error) {
    if ($("#videos")) notify(error.message);
  }
}
function videoCard(v, i) {
  const ready = v.state === "ready";
  const actions = ready
    ? btn("video", "Смотреть", "v-open " + i, "primary") +
      btn("chart-no-axes-column", "Аналитика", "v-stats " + i, "line") +
      btn("link", "Новая ссылка", "v-reissue " + i, "line") +
      (v.heading ? btn("", "Снять текст", "v-unpublish-notes " + i, "line") : "") +
      btn("", "Удалить", "v-delete " + i, "danger")
    : btn("", "Удалить публикацию", "v-delete " + i, "danger");
  const cover = tiles && ready
    ? btn("", `<img loading="lazy" src="./api/video-preview/${encodeURIComponent(v.video_id)}" alt=""><span aria-hidden="true">▶</span>`, "v-open " + i, "poster", "Смотреть " + escapeHTML(v.title))
    : "";
  return `<article class="video-card${tiles ? " tile" : ""}">${cover}
 <div class="video-row"><h2>${escapeHTML(v.heading || v.title)}</h2><span class="pill s${ready ? 1 : 3}">${videoStates[v.state] || "Недоступно"}</span></div>
 ${v.description ? `<p class="sub">${escapeHTML(v.description)}</p>` : ""}
 <p class="sub">${timestamp(v.created_at)} МСК · ${escapeHTML({ browser: "Кабинет", web: "Кабинет", macshot: "MacShot", mcp: "MCP" }[v.source] || v.source)}${v.duration ? " · " + durationLabel(v.duration) : ""} · ♥&nbsp;${Number(v.hearts)}</p>
 ${v.landings?.length ? '<p class="sub">На страницах · ' + v.landings.map(escapeHTML).join(", ") + "</p>" : ""}
 <p class="sub">Оригинал · ${videoSize(v.size)} &nbsp; Версии · ${videoSize(v.versions_size)}</p>
 ${v.links
   .map((link, j) => {
     const key = i + " " + j;
     const open = ["active", "waiting"].includes(link.status);
     const label = {
       revoked: "Отозвана",
       expired: "Истекла",
       active: "Действует",
       waiting: "Ожидание",
       unavailable: "Недоступна",
     }[link.status];
     return `<div class="video-row video-link"><span>№${j + 1} · ${label}${link.expires_at && link.status !== "revoked" ? " " + (open ? "до " : "") + timestamp(link.expires_at) + " МСК" : ""}</span><div class="video-row">${open && (ready || (publicView && link.url)) ? btn("eye", "", "v-open " + key, "", "Смотреть без учёта в статистике") : ""}${open && link.url ? btn("copy", "", "v-copy " + key, "", "Копировать ссылку") : ""}${ready ? btn("chart-no-axes-column", "", "v-stats " + key, "", "Аналитика ссылки") : ""}${open ? btn("", "Отозвать", "v-revoke " + key, "danger") : ""}</div></div>`;
   })
   .join("")}
 ${v.requests.map((r, j) => `<div class="video-row video-link">Запрос · ${timestamp(r.created_at)} МСК · ${escapeHTML(r.contact)} ${btn("", "Прочитано", "v-dismiss " + i + " " + j, "line")}</div>`).join("")}
 ${actions ? `<div class="video-row video-actions">${actions}</div>` : ""}</article>`;
}
function progressPanel(p, duration) {
  if (!p?.count) return "";
  return `<section class="video-detail">
    <div class="between"><h3>Глубина просмотра</h3><b>${p.mean.toLocaleString("ru-RU")}%</b></div>
    <p class="sub">Среднее по действующим ссылкам за всё время. Повтор одного фрагмента не увеличивает процент.</p>
    <h4>Последние просмотры</h4>
    ${p.recent.map(r => `<div class="coverage"><progress max="100" value="${Number(r.percent)}"></progress><b>${r.percent.toLocaleString("ru-RU")}%</b></div>
    <small>Позиция · ${durationLabel(r.position)} из ${durationLabel(duration)}</small>`).join("")}
  </section>`;
}
async function providerPanel(panel, video_id, days) {
  try {
    const k = await videoAPI("analytics", { video_id, days });
    if (k.unavailable) throw Error();
    const metrics = [["Загрузки плеера",k.player_loads],["Просмотры",k.views],
      ["Уникальные сессии",k.unique_views],["Время просмотра",durationLabel(k.watch_time)]];
    const groups = {devices:"Устройства",browsers:"Браузеры",countries:"Страны",oses:"Системы"};
    panel.innerHTML = `<h3>Kinescope · весь ролик</h3>
      <p class="sub">За ${days} дн. по всем источникам, включая возможные просмотры владельца. Счётчики Share и Kinescope не складываются.</p>
      <div class="video-numbers">${metrics.map(([label,n])=>`<div><div class="sub">${label}</div><b>${escapeHTML(String(n))}</b></div>`).join("")}</div>
      ${Object.entries(groups).map(([field,label])=>{
        const top = k.top?.[field] || [];
        return top.length ? `<h4>${label} · просмотры</h4>${top.map(r=>`<div class="between"><span>${escapeHTML(r.name)}</span><b>${Number(r.views)}</b></div>`).join("")}` : "";
      }).join("")}`;
  } catch {
    panel.textContent = "Сводка Kinescope временно недоступна. Данные Share показаны выше.";
  }
}
async function videoStats(v, j, period = 7) {
  const s = await videoAPI("stats", {
    video_id: v.video_id,
    days: period,
    link_id: v.links[j]?.link_id,
  });
  const values = [
    ["Входы", Number(s.entries)],
    ["Старты", Number(s.starts)],
    ["Досмотры", Number(s.completions)],
    ["Просмотрено", durationLabel(s.seconds)],
    ["Буферизации", Number(s.buffers)],
    ["Сердечки за всё время", Number(v.hearts)],
  ];
  const peak = Math.max(1, ...s.daily.map((d) => d.starts));
  drawer.innerHTML = `<div class="between topline">Видео · ${v.links[j] ? "Ссылка №" + (j + 1) : "Все ссылки"} ${btn("x", "", "close", "", "Закрыть")}</div>
 <h2 id="publication">${escapeHTML(v.title)}</h2>
 <div class="chart"><div class="between period"><h3>Старты по дням</h3><div class="switch">${[7, 14, 30].map((n) => btn("", n + " дн.", "v-span " + n, n === period ? "on" : "")).join("")}</div></div>
 <div class="video-bars">${s.daily.map((d) => `<div style="height:${(100 * d.starts) / peak}%" title="${escapeHTML(d.date)} · ${Number(d.starts)}"></div>`).join("")}</div>
 <div class="between sub">${escapeHTML(s.daily[0]?.date || "")} – ${escapeHTML(s.daily.at(-1)?.date || "")} МСК</div>
 <div class="video-numbers">${values.map(([k, n]) => `<div><div class="sub">${k}</div><b>${n}</b></div>`).join("")}</div></div>
 <p>Качество · ${
   Object.entries(s.qualities)
     .map(([q, n]) => escapeHTML(q) + " · " + durationLabel(n))
     .join(", ") || "нет данных"
 }</p><p class="sub">Старт после 5 секунд просмотра. Досмотр от 95% за один или несколько сеансов в одном браузере по одной ссылке. Просмотры владельца исключены. Сердечки суммируются по всем ссылкам.</p>
 ${progressPanel(s.progress, v.duration)}
 ${v.links[j] ? "" : '<section class="video-detail" id="cloud-stats" aria-live="polite">Загрузка сводки Kinescope…</section>'}`;
  const panel = drawer.querySelector("#cloud-stats");
  if (panel) void providerPanel(panel, v.video_id, period);
  if (!drawer.open) drawer.showModal();
  changeVideoPeriod = (n) => videoStats(v, j, n);
}
let changeVideoPeriod;
async function videoAction(action, i, j) {
  const v = videos[i],
    link = v?.links[j];
  const updateVideo = async (name, fields) => {
    await videoAPI(name, fields);
    modal.close();
    await refreshVideos();
    pollInbox();
  };
  switch (action) {
    case "v-refresh":
      return refreshVideos();
    case "v-stats":
      return videoStats(v, j);
    case "v-span":
      return changeVideoPeriod(i);
    case "v-open": {
      const target = link || v.links.find((l) => l.status === "active" && l.url);
      if (publicView && target?.url)
        return window.open(target.url, "_blank", "noopener,noreferrer");
      const { embed_id } = await videoAPI("watch", { video_id: v.video_id });
      if (!/^[a-zA-Z0-9_-]{1,128}$/.test(embed_id || ""))
        throw Error("Плеер недоступен.");
      popup(
        escapeHTML(v.title),
        `<iframe class="owner-player" title="Видеоплеер" referrerpolicy="origin"
          allow="fullscreen; encrypted-media; picture-in-picture"
          src="https://kinescope.io/embed/${embed_id}"></iframe>
          <p class="sub">Личный просмотр без учёта в статистике Share. Для отправки создайте или скопируйте ссылку в кабинете.</p>`,
      );
      return;
    }
    case "v-copy":
      await navigator.clipboard.writeText(link.url);
      return notify("Ссылка скопирована");
    case "v-dismiss":
      return updateVideo("dismiss", { id: v.requests[j].id });
    case "v-revoke":
      return popup(
        "Отозвать ссылку №" + (j + 1) + "?",
        "<p>Остальные ссылки продолжат работать.</p>",
        "Отозвать",
        () => updateVideo("revoke", { link_id: link.link_id }),
        true,
      );
    case "v-reissue":
      return popup(
        "Создать ещё одну ссылку?",
        "<p>Срок новой ссылки — 6 месяцев. Старые адреса продолжат работать.</p>",
        "Создать",
        () => updateVideo("reissue", { video_id: v.video_id }),
      );
    case "v-unpublish-notes":
      return popup("Снять текст с видео?",
        "<p>Название вернётся к исходному. Описание, резюме и расшифровка исчезнут со всех ссылок. Сам ролик останется доступен.</p>",
        "Снять текст", () => updateVideo("remove_notes", {video_id:v.video_id, revision:v.notes_revision, confirm:true}), true);
    case "v-delete": {
      const ready = v.state === "ready";
      const title = "<p>«" + escapeHTML(v.title) + "»</p>" +
        (v.landings?.length ? "<p><strong>Видео перестанет работать на страницах</strong></p><ul>" +
          v.landings.map(t => "<li>" + escapeHTML(t) + "</li>").join("") + "</ul>" : "");
      return popup(
        "Удалить публикацию?",
        title + (ready
          ? '<p>По умолчанию видео удалится и из Kinescope.</p><label class="keep-video"><input type="checkbox" id="keep-kinescope">Оставить видео в Kinescope</label>'
          : "<p>Готовность видео не подтверждена. Можно удалить только публикацию в Share.</p>"),
        "Продолжить",
        () => {
          const keep = !ready || $("#keep-kinescope").checked;
          popup(
            keep ? "Удалить только из Share?" : "Удалить из Share и Kinescope?",
            title + "<p>Все ссылки на ролик закроются. " +
              (keep ? "Share не будет удалять видео из Kinescope." : "Восстановить видео будет нельзя.") + "</p>",
            keep ? "Удалить из Share" : "Удалить навсегда",
            () => updateVideo("delete", {
              video_id: v.video_id,
              confirm: true,
              keep_kinescope: keep,
            }),
            true,
          );
        },
        true,
      );
    }
    case "v-upload":
      if (transfer) return notify("Сначала завершите текущую загрузку.");
      return chooseVideo();
    case "v-retry":
      return void sendVideo(transfer);
    case "v-cancel": {
      const task = transfer;
      task.abort.abort();
      if (task.job_id) await videoAPI("cancel", { job_id: task.job_id });
      transfer = null;
      transferStatus();
      return refreshVideos();
    }
  }
}
function chooseVideo() {
  popup(
    "Загрузить видео",
    `<div class="video-file"><label>Название<input id="video-title" maxlength="100" value="Запись экрана"></label><label>MP4 до 1 ГиБ<input type="file" id="video-file" accept="video/mp4,.mp4"></label><video hidden controls muted></video><p class="sub">Видео отправится напрямую в Kinescope. Не закрывайте вкладку во время передачи.</p></div>`,
    "Загрузить",
    async () => {
      const file = $("#video-file").files[0],
        title = $("#video-title").value.trim();
      if (
        !file ||
        !title ||
        !file.size ||
        file.size > 2 ** 30 ||
        !/\.mp4$/i.test(file.name) ||
        (file.type && file.type !== "video/mp4") ||
        (await file.slice(4, 8).text()) !== "ftyp"
      )
        throw Error("Укажите название и выберите MP4 до 1 ГиБ.");
      transfer = { file, title, request_id: crypto.randomUUID() };
      modal.close();
      void sendVideo(transfer);
    },
  );
  const preview = $(".video-file video");
  let url;
  $("#video-file").onchange = (e) => {
    if (url) URL.revokeObjectURL(url);
    const file = e.target.files[0];
    preview.hidden = !file;
    if (file) preview.src = url = URL.createObjectURL(file);
  };
  modal.addEventListener(
    "close",
    () => {
      if (url) URL.revokeObjectURL(url);
    },
    { once: true },
  );
}
function transferStatus() {
  const el = $("#transfer"),
    t = transfer;
  if (!el) return;
  el.innerHTML = t
    ? `<div class="video-card"><div class="video-row"><b>${escapeHTML(t.title)}</b>${t.failed ? "Передача прервана" : Math.floor(((t.offset || 0) * 100) / t.file.size) + "%"}</div><progress max="${t.file.size}" value="${t.offset || 0}"></progress>${t.failed ? btn("", "Повторить", "v-retry", "primary") : ""}${t.job_id || t.failed ? btn("", "Отменить", "v-cancel", "line") : ""}</div>`
    : "";
}
async function sendVideo(t) {
  t.abort = new AbortController();
  t.failed = false;
  transferStatus();
  try {
    const { file, title, request_id } = t;
    if (!t.job_id)
      t.job_id = (
        await videoAPI("begin", {
          title,
          size: file.size,
          mime: "video/mp4",
          request_id,
        })
      ).job_id;
    const { job_id } = t;
    transferStatus();
    if (!t.sent) {
      const { upload_url } = await videoAPI("ticket", { job_id });
      const url = new URL(upload_url);
      if (
        url.protocol !== "https:" ||
        !/^(?:[a-z0-9-]+-)?uploader(?:-[0-9]+)?\.kinescope\.io$/.test(url.hostname) ||
        (url.search && !/^\?id=[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(url.search)) || url.hash || url.port ||
        url.username ||
        url.password ||
        !/^\/v2\/upload\/[a-f0-9-]{36}$/i.test(url.pathname)
      )
        throw Error();
      async function chunk(end) {
        const patch = end !== undefined;
        const response = await fetch(url, {
          method: patch ? "PATCH" : "HEAD",
          credentials: "omit",
          redirect: "error",
          cache: "no-store",
          referrerPolicy: "no-referrer",
          signal: t.abort.signal,
          headers: {
            "Tus-Resumable": "1.0.0",
            ...(patch && {
              "Content-Type": "application/offset+octet-stream",
              "Upload-Offset": String(t.offset),
            }),
          },
          body: patch ? file.slice(t.offset, end) : undefined,
        });
        const offset = response.headers.get("Upload-Offset");
        if (
          !response.ok ||
          !/^\d+$/.test(offset) ||
          Number(offset) > file.size ||
          (patch && Number(offset) !== end)
        )
          throw Error();
        t.offset = Number(offset);
        transferStatus();
      }
      await chunk();
      while (t.offset < file.size)
        await chunk(Math.min(file.size, t.offset + 8 * 1024 * 1024));
      t.sent = true;
    }
    if (t.abort.signal.aborted) return;
    await videoAPI("finish", { job_id });
    if (transfer !== t) return;
    transfer = null;
    notify("Передача завершена");
    await refreshVideos();
  } catch {
    t.failed = true;
  } finally {
    transferStatus();
  }
}
