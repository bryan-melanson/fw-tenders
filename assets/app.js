(function () {
  'use strict';
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (_) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) { /* private mode */ } },
  };
  const saved = new Set(store.get('ft.saved', []));
  const now = Date.now();
  const DAY = 86400000;
  let apply = null; // set on the index page

  function daysLeft(iso) {
    if (!iso) return null;
    const t = Date.parse(iso);
    return isNaN(t) ? null : (t - now) / DAY;
  }

  // Days-left badges and countdowns are computed in the browser so they stay right between builds.
  document.querySelectorAll('.badge[data-closes]').forEach(function (b) {
    const d = daysLeft(b.dataset.closes);
    if (d === null) return;
    const n = Math.max(0, Math.ceil(d));
    b.textContent = d < 1 ? 'Closes today' : n + (n === 1 ? ' day left' : ' days left');
    b.classList.toggle('urgent', d <= 7);
    b.classList.toggle('mid', d > 7 && d <= 14);
  });
  document.querySelectorAll('.countdown[data-closes]').forEach(function (c) {
    const d = daysLeft(c.dataset.closes);
    if (d === null) return;
    if (d < 1) { const h = Math.max(0, Math.floor(d * 24)); c.textContent = h + (h === 1 ? ' hour' : ' hours'); }
    else { const n = Math.ceil(d); c.textContent = n + (n === 1 ? ' day' : ' days'); }
  });

  // Save buttons (cards and detail page).
  function paintSaves() {
    document.querySelectorAll('[data-ref].save, [data-ref].save-wide').forEach(function (btn) {
      const on = saved.has(btn.dataset.ref);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (btn.classList.contains('save-wide')) btn.textContent = on ? 'Saved' : 'Save';
    });
    const st = document.getElementById('st-saved');
    if (st) st.textContent = String(saved.size);
  }
  document.addEventListener('click', function (ev) {
    const btn = ev.target.closest('.save, .save-wide');
    if (!btn) return;
    const ref = btn.dataset.ref;
    if (saved.has(ref)) saved.delete(ref); else saved.add(ref);
    store.set('ft.saved', Array.from(saved));
    paintSaves();
    if (apply) apply();
  });

  // Notes on the detail page.
  const notes = document.getElementById('notes');
  if (notes) {
    const key = 'ft.notes.' + notes.dataset.ref;
    notes.value = store.get(key, '');
    notes.addEventListener('input', function () { store.set(key, notes.value); });
  }

  // Index page filtering.
  const list = document.getElementById('list');
  if (list) {
    const cards = Array.from(list.querySelectorAll('.card'));
    const q = document.getElementById('q');
    const region = document.getElementById('region');
    const sort = document.getElementById('sort');
    const view = document.getElementById('view');
    const chips = Array.from(document.querySelectorAll('.chip'));
    const count = document.getElementById('count');
    const clear = document.getElementById('clear');
    const empty = document.getElementById('empty');
    const prefs = store.get('ft.filters', {});
    const active = new Set(prefs.kw || []);
    if (prefs.sort) sort.value = prefs.sort;
    if (prefs.view) view.value = prefs.view;

    const soon = cards.filter(function (c) { const d = daysLeft(c.dataset.closes); return d !== null && d <= 7; }).length;
    const stSoon = document.getElementById('st-soon');
    if (stSoon) stSoon.textContent = String(soon);

    apply = function () {
      const text = q.value.trim().toLowerCase();
      chips.forEach(function (c) { c.setAttribute('aria-pressed', active.has(c.dataset.kw) ? 'true' : 'false'); });
      let shown = 0;
      cards.forEach(function (c) {
        const kws = c.dataset.kw ? c.dataset.kw.split('|') : [];
        const ok =
          (active.size === 0 || kws.some(function (k) { return active.has(k); })) &&
          (!text || c.dataset.text.indexOf(text) !== -1) &&
          (!region.value || c.dataset.region === region.value) &&
          (view.value !== 'saved' || saved.has(c.dataset.ref)) &&
          (view.value !== 'new' || c.dataset.new === '1');
        c.hidden = !ok;
        if (ok) shown++;
      });
      const key = sort.value;
      cards.slice().sort(function (a, b) {
        if (key === 'score') return Number(b.dataset.score) - Number(a.dataset.score);
        if (key === 'published') return (b.dataset.published || '').localeCompare(a.dataset.published || '');
        return (a.dataset.closes || '9999').localeCompare(b.dataset.closes || '9999');
      }).forEach(function (c) { list.appendChild(c); });
      count.textContent = 'Showing ' + shown + ' of ' + cards.length + ' matches';
      empty.hidden = shown !== 0;
      clear.hidden = !(active.size || text || region.value || view.value !== 'all');
      store.set('ft.filters', { kw: Array.from(active), sort: sort.value, view: view.value });
    };

    chips.forEach(function (c) {
      c.addEventListener('click', function () {
        const k = c.dataset.kw;
        if (active.has(k)) active.delete(k); else active.add(k);
        apply();
      });
    });
    [q, region, sort, view].forEach(function (el) { el.addEventListener('input', apply); });
    clear.addEventListener('click', function () {
      active.clear(); q.value = ''; region.value = ''; view.value = 'all'; apply();
    });
    apply();
  }
  paintSaves();
})();
