/* Side panels (the menu on the left and the list of chats): drag the edge to resize, ‹ collapse to a thin rail, › expand,
   📌 pin. A pinned panel stays open (the default). An unpinned one shrinks to the rail when the pointer leaves it, and
   opens over the page again while the pointer is on the rail. Size, collapsed and pinned are remembered in this browser. */
import { h } from './core.js';

export function dockPanel(el, grid, { key, cssVar, min = 170, max = 520, width = 250, rail = 46 }) {
  const KEY = 'askdata.panel.' + key;
  let S = { w: width, docked: true, pinned: true };
  try { S = { ...S, ...JSON.parse(localStorage.getItem(KEY) || '{}') }; } catch { /* private window: defaults */ }
  S.w = Math.max(min, Math.min(max, Number(S.w) || width));
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch { /* private window */ } };
  el.classList.add('dock');
  const pinBtn = h('button', { class: 'btn sm dock-pin', onclick: () => { S.pinned = !S.pinned; if (!S.pinned) el.classList.remove('peek'); paint(); } });
  const closeBtn = h('button', { class: 'btn sm dock-close', onclick: () => { S.docked = !S.docked; el.classList.remove('peek'); paint(); } });
  const openBtn = h('button', { class: 'btn sm dock-open', title: 'Expand the panel', onclick: () => { S.docked = true; paint(); } }, '›');
  const bar = h('div', { class: 'dock-bar' }, closeBtn, h('span', { class: 'spacer' }), pinBtn);
  const grip = h('div', { class: 'dock-grip', role: 'separator', 'aria-orientation': 'vertical', title: 'Drag to resize (double-click to reset)' });
  el.prepend(bar); el.append(h('div', { class: 'dock-rail' }, openBtn), grip);
  // the saved width, but never more than 40% of the window (a smaller window or a higher browser zoom would leave the page no room)
  const eff = () => Math.max(min, Math.min(S.w, Math.round(window.innerWidth * 0.4)));
  function paint() {
    const open = S.docked;
    el.classList.toggle('collapsed', !open);
    grid.style.setProperty(cssVar, (open ? eff() : rail) + 'px');
    el.style.setProperty('--dock-w', eff() + 'px');
    closeBtn.textContent = open ? '‹ Collapse' : '› Expand'; closeBtn.title = open ? 'Collapse to a thin bar (point at the bar to peek)' : 'Keep the panel open';
    pinBtn.textContent = S.pinned ? '📌 Pinned' : '📌 Pin'; pinBtn.classList.toggle('primary', S.pinned);
    pinBtn.title = S.pinned ? 'Pinned: the panel stays open. Click to let it hide when you move away' : 'Click to keep the panel open';
    save();
  }
  grip.addEventListener('pointerdown', e => {
    e.preventDefault(); grip.setPointerCapture(e.pointerId);
    const x0 = e.clientX, w0 = S.w; document.body.classList.add('dock-resizing');
    const move = ev => { S.w = Math.max(min, Math.min(max, w0 + ev.clientX - x0)); grid.style.setProperty(cssVar, eff() + 'px'); el.style.setProperty('--dock-w', eff() + 'px'); };
    const up = () => { grip.removeEventListener('pointermove', move); grip.removeEventListener('pointerup', up); document.body.classList.remove('dock-resizing'); paint(); window.dispatchEvent(new Event('resize')); };
    grip.addEventListener('pointermove', move); grip.addEventListener('pointerup', up);
  });
  grip.addEventListener('dblclick', () => { S.w = width; paint(); window.dispatchEvent(new Event('resize')); });
  let peekTimer;
  el.addEventListener('mouseenter', () => { if (el.classList.contains('collapsed')) { clearTimeout(peekTimer); peekTimer = setTimeout(() => el.classList.add('peek'), 250); } });
  el.addEventListener('mouseleave', () => {
    clearTimeout(peekTimer); el.classList.remove('peek');
    if (!S.pinned && S.docked && !document.body.classList.contains('dock-resizing')) { S.docked = false; paint(); }   // unpinned: hides when you move away
  });
  const onResize = () => { if (!el.isConnected) return window.removeEventListener('resize', onResize); grid.style.setProperty(cssVar, (S.docked ? eff() : rail) + 'px'); el.style.setProperty('--dock-w', eff() + 'px'); };
  window.addEventListener('resize', onResize);
  paint();
}
