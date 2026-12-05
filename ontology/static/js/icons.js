// The icons of the knowledge graph picture: simple outline shapes on a 24 x 24 grid, drawn in the colour of their kind.
// The rules that choose one for a class are in app/icons.py; a person can choose another one on the graph screen.
const P = {
  person: '<circle cx="12" cy="7" r="3.6"/><path d="M5 21v-2a7 7 0 0 1 14 0v2"/>',
  graduation: '<path d="M2 9l10-5 10 5-10 5zM6 11.5V16c0 1.5 3 3 6 3s6-1.5 6-3v-4.5"/>',
  building: '<path d="M4 21V5l8-3v19M12 9h8v12M7 8h2M7 12h2M7 16h2M15 13h2M15 17h2M3 21h18"/>',
  bank: '<path d="M3 9l9-6 9 6M5 9v9M9 9v9M15 9v9M19 9v9M3 21h18"/>',
  factory: '<path d="M3 21V10l6 4v-4l6 4V6h4v15zM7 17h2M12 17h2M17 17h2"/>',
  place: '<path d="M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z"/><circle cx="12" cy="10" r="2.5"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
  home: '<path d="M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10"/>',
  product: '<path d="M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10"/>',
  cube: '<path d="M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10"/>',
  tractor: '<circle cx="7" cy="17" r="3.5"/><circle cx="18" cy="18" r="2.5"/><path d="M3 17V9h7l2 5h6v-4h2v8M10 9V5h3"/>',
  vehicle: '<path d="M3 14l2-6h14l2 6v4H3zM3 14h18"/><circle cx="7.5" cy="18" r="1.8"/><circle cx="16.5" cy="18" r="1.8"/>',
  truck: '<path d="M2 6h12v10H2zM14 10h4l4 3v3h-8"/><circle cx="6" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
  plane: '<path d="M21 3L3 11l7 3 3 7zM10 14l11-11"/>',
  cart: '<path d="M3 4h3l2.5 11h10l2-8H7"/><circle cx="9.5" cy="19.5" r="1.5"/><circle cx="17.5" cy="19.5" r="1.5"/>',
  receipt: '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"/>',
  money: '<circle cx="12" cy="12" r="9"/><path d="M14.5 9c-.5-1-1.4-1.6-2.5-1.6-1.4 0-2.5.8-2.5 2s1 1.7 2.5 2.1 2.5.8 2.5 2-1.1 2-2.5 2c-1.1 0-2-.6-2.5-1.6M12 5.5v1.9M12 16.6v1.9"/>',
  document: '<path d="M6 2h8l5 5v15H6zM14 2v5h5M9 12h7M9 16h7"/>',
  event: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  process: '<path d="M4 12a8 8 0 0 1 14-5l2 2M20 12a8 8 0 0 1-14 5l-2-2M20 4v5h-5M4 20v-5h5"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5zM3 12.5l9 5 9-5M3 17l9 5 9-5"/>',
  chart: '<path d="M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-3"/>',
  rule: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
  system: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 21h8M12 16v5"/>',
  database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  network: '<circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.2 11l7.6-4M8.2 13l7.6 4"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>',
  award: '<circle cx="12" cy="9" r="6"/><path d="M8.5 14L7 22l5-3 5 3-1.5-8"/>',
  heart: '<path d="M12 21s-8-5.2-8-11a4.5 4.5 0 0 1 8-2.5A4.5 4.5 0 0 1 20 10c0 5.8-8 11-8 11z"/>',
  pill: '<path d="M10.5 3.5l10 10a4.2 4.2 0 0 1-6 6l-10-10a4.2 4.2 0 0 1 6-6zM8 8l6 6"/>',
  book: '<path d="M3 5h6a3 3 0 0 1 3 3v12a2 2 0 0 0-2-2H3zM21 5h-6a3 3 0 0 0-3 3v12a2 2 0 0 1 2-2h7z"/>',
  bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  leaf: '<path d="M5 19c0-8 5-14 15-14 0 10-6 15-14 15M5 19l8-8"/>',
  lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  flag: '<path d="M5 21V4M5 4h12l-2 4 2 4H5"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',
  phone: '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
  tool: '<path d="M14 6a4 4 0 0 0 5 5l-9 9a2.1 2.1 0 0 1-3-3l9-9a4 4 0 0 1-2-2z"/>',
  cloud: '<path d="M7 18a4 4 0 0 1-.5-8A6 6 0 0 1 18 9a4.5 4.5 0 0 1 0 9z"/>',
  star: '<path d="M12 3l2.8 6 6.2.7-4.6 4.3 1.3 6.2L12 17l-5.7 3.2L7.6 14 3 9.7 9.2 9z"/>',
  scale: '<path d="M12 3v18M6 21h12M5 7h14M5 7l-3 7a3 3 0 0 0 6 0zM19 7l-3 7a3 3 0 0 0 6 0z"/>',
  tag: '<path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8.5" r="1.3"/>',
};
// the colour of each icon on the dark tile
const C = { person: '#22e6ff', graduation: '#22e6ff', building: '#b794f6', bank: '#b794f6', factory: '#b794f6', place: '#7ee787', globe: '#7ee787', home: '#7ee787', leaf: '#7ee787',
  product: '#ffe94a', cube: '#ffe94a', tractor: '#ffe94a', vehicle: '#ffe94a', truck: '#ffe94a', plane: '#ffe94a', cart: '#ffe94a', event: '#ffa94d', clock: '#ffa94d',
  document: '#8ec5ff', receipt: '#8ec5ff', book: '#8ec5ff', mail: '#8ec5ff', process: '#ff8ad8', layers: '#ff8ad8', money: '#c6ff3d', chart: '#c6ff3d', target: '#c6ff3d', award: '#c6ff3d',
  system: '#5eead4', database: '#5eead4', network: '#5eead4', cloud: '#5eead4', phone: '#5eead4', rule: '#ff8a80', lock: '#ff8a80', flag: '#ff8a80', scale: '#ff8a80',
  heart: '#ff6b81', pill: '#ff6b81', bolt: '#ffd166', tool: '#ffd166', star: '#ffd166', tag: '#ffd166' };

export const ICON_NAMES = Object.keys(P);
export const iconColour = k => C[k] || '#ffe94a';
/** SVG markup of an icon, drawn in `size` pixels. */
export function iconSvg(name, size = 24, colour) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="${colour || iconColour(name)}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${P[name] || P.cube}</svg>`;
}
/** The inner shapes, to place inside an SVG group. */
export const iconPath = name => P[name] || P.cube;
