// Kitchen dashboard: native Cookidoo recipe view. Loads one recipe only when tapped.
(() => {
  const HASH = '#rezept';
  const VARS = ['--primary-color', '--text-primary-color', '--primary-text-color', '--secondary-text-color', '--primary-background-color', '--card-background-color', '--secondary-background-color', '--divider-color'];
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined && text !== null) e.textContent = text; return e; };
  const done = new Map(); // recipe id -> ticked rows, kept until reload
  let host = null, lock = null, token = 0;

  const navigate = () => window.dispatchEvent(new CustomEvent('location-changed', { detail: { replace: false } }));
  const minutes = (s) => { const m = Math.round(s / 60); return m >= 60 ? `${Math.floor(m / 60)} Std.${m % 60 ? ` ${m % 60} Min.` : ''}` : `${m} Min.`; };
  // Thermomix symbols are private-use glyphs of the Cookidoo font and do not render here.
  const clean = (t) => t.replace(/[-]/g, '⚙');

  const close = () => {
    token++;
    if (host) host.remove();
    host = null;
    if (lock) { lock.release().catch(() => {}); lock = null; }
  };
  const sync = () => { if (host && location.hash !== HASH) close(); };
  ['location-changed', 'hashchange', 'popstate'].forEach((n) => window.addEventListener(n, sync));

  const back = () => {
    if (history.state && history.state.kuecheRecipe) history.back();
    else { history.replaceState(null, '', location.pathname); navigate(); close(); }
  };

  const tick = (id, key, node) => {
    const set = done.get(id) || new Set(); done.set(id, set);
    node.classList.toggle('done', set.has(key));
    node.addEventListener('click', () => { set.has(key) ? set.delete(key) : set.add(key); node.classList.toggle('done', set.has(key)); });
  };

  const style = `
    :host{position:fixed;inset:0;z-index:1000;display:flex;flex-direction:column;background:var(--primary-background-color,#111);color:var(--primary-text-color,#eee);font-family:Roboto,sans-serif}
    header{display:flex;gap:16px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--divider-color,#444)}
    header img{width:96px;height:72px;object-fit:cover;border-radius:12px;flex:none}
    .title{flex:1;min-width:0}
    h1{margin:0;font-size:28px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    .meta{font-size:20px;color:var(--secondary-text-color,#aaa)}
    button{min-height:64px;min-width:64px;padding:0 20px;font:inherit;font-size:22px;border:2px solid var(--divider-color,#444);border-radius:16px;background:var(--card-background-color,#222);color:inherit;cursor:pointer}
    button.add{background:var(--primary-color,#03a9f4);color:var(--text-primary-color,#fff);border-color:transparent;white-space:nowrap}
    button.add:disabled{background:var(--card-background-color,#222);color:var(--primary-text-color,#eee);border-color:var(--divider-color,#444);cursor:default}
    button[hidden]{display:none}
    main{flex:1;min-height:0;display:grid;grid-template-columns:400px minmax(0,1fr)}
    section{overflow-y:auto;overscroll-behavior:contain;padding:8px 16px 48px}
    section.left{border-right:1px solid var(--divider-color,#444)}
    h2{font-size:22px;margin:12px 0 4px}
    .ing{display:flex;gap:12px;padding:10px 0;font-size:21px;border-bottom:1px solid var(--divider-color,#444);cursor:pointer}
    .ing{align-items:center}
    .ing img,.ing .noicon{width:48px;height:48px;flex:none;border-radius:10px}
    .ing img{background:#fff;object-fit:contain}
    .ing b{width:90px;flex:none}
    .ing small{display:block;font-size:17px;color:var(--secondary-text-color,#aaa)}
    .step b{font-weight:800;color:var(--primary-color,#03a9f4)}
    .step{display:flex;gap:16px;padding:14px 8px;font-size:24px;line-height:1.4;white-space:pre-line;border-bottom:1px solid var(--divider-color,#444);cursor:pointer}
    .num{width:40px;height:40px;flex:none;border-radius:50%;display:flex;align-items:center;justify-content:center;background:var(--primary-color,#03a9f4);color:var(--text-primary-color,#fff);font-size:20px}
    .done{opacity:.4}
    .ing.done{text-decoration:line-through}
    .msg{padding:32px;font-size:24px}
    .note{font-size:19px;color:var(--secondary-text-color,#aaa)}
  `;

  window.kuecheOpenRecipe = async (hass, ref, source) => {
    close();
    const mine = ++token;
    host = el('div');
    if (source) { const cs = getComputedStyle(source); VARS.forEach((v) => { const x = cs.getPropertyValue(v); if (x) host.style.setProperty(v, x); }); }
    const root = host.attachShadow({ mode: 'open' });
    const header = el('header'); const main = el('main');
    const title = el('div', 'title'); title.append(el('h1', null, 'Rezept lädt …'));
    const shut = el('button', null, '✕ Zurück'); shut.addEventListener('click', back);
    const add = el('button', 'add', '＋ Heute kochen'); add.hidden = true;
    header.append(title, add, shut);
    root.append(el('style', null, style), header, main);
    ['touchstart', 'touchmove', 'touchend'].forEach((n) => host.addEventListener(n, (e) => e.stopPropagation(), { passive: true }));
    document.body.append(host);
    if (location.hash !== HASH) { history.pushState({ kuecheRecipe: true }, '', location.pathname + HASH); navigate(); }
    if (navigator.wakeLock) navigator.wakeLock.request('screen').then((l) => { if (mine === token) lock = l; else l.release(); }).catch(() => {});

    let r;
    try {
      const res = await hass.callWS({ type: 'call_service', domain: 'cookidoo', service: 'get_recipe_details', service_data: { recipe_id: ref }, return_response: true });
      r = res.response;
    } catch (err) {
      if (mine !== token) return;
      title.replaceChildren(el('h1', null, 'Rezept nicht verfügbar'));
      const box = el('div', 'msg', (err && err.message) || 'Unbekannter Fehler');
      if (String(ref).startsWith('https://cookidoo.')) {
        const b = el('button', null, 'In Cookidoo öffnen'); b.addEventListener('click', () => window.location.assign(ref));
        box.append(el('br'), el('br'), b);
      }
      main.replaceChildren(box);
      return;
    }
    if (mine !== token) return;

    const meta = [r.total_time && `Gesamt ${minutes(r.total_time)}`, r.active_time && `Aktiv ${minutes(r.active_time)}`, r.servings && `${r.servings} Portionen`].filter(Boolean).join(' · ');
    title.replaceChildren(el('h1', null, r.name), el('div', 'meta', meta));
    if (r.thumbnail) { const img = el('img'); img.src = r.thumbnail; img.alt = ''; header.prepend(img); }

    const planned = () => { add.textContent = '✓ Heute geplant'; add.disabled = true; };
    add.hidden = false;
    add.addEventListener('click', async () => {
      add.disabled = true; add.textContent = 'Wird geplant …';
      try {
        await hass.callWS({ type: 'call_service', domain: 'cookidoo', service: 'add_to_meal_plan', service_data: { recipe_id: r.id } });
        window.__kuecheMealPlan = (window.__kuecheMealPlan || 0) + 1; // tells the recipe cards to reload
        planned();
      } catch (err) { add.disabled = false; add.textContent = '⚠ Nochmal versuchen'; }
    });
    hass.callWS({ type: 'call_service', domain: 'cookidoo', service: 'get_meal_plan', service_data: { days_before: 0, days_after: 0 }, return_response: true })
      .then((res) => { if (res.response.days.some((d) => d.recipes.some((x) => x.id === r.id))) planned(); })
      .catch(() => {});

    const left = el('section', 'left'); left.append(el('h2', null, 'Zutaten'));
    r.ingredients.forEach((i, n) => {
      const row = el('div', 'ing');
      if (i.icon) { const img = el('img'); img.src = i.icon; img.alt = ''; row.append(img); } else row.append(el('span', 'noicon'));
      row.append(el('b', null, i.amount));
      const text = el('span', null, i.name);
      if (i.note) text.append(el('small', null, i.note));
      if (i.alternative) text.append(el('small', null, 'oder ' + i.alternative));
      row.append(text);
      tick(r.id, 'i' + n, row); left.append(row);
    });
    if (r.utensils.length) left.append(el('h2', null, 'Zubehör'), el('div', 'note', r.utensils.join(', ')));
    r.notes.forEach((t) => left.append(el('h2', null, 'Hinweis'), el('div', 'note', clean(t))));

    const right = el('section'); let n = 0;
    r.step_groups.forEach((g) => {
      if (g.title) right.append(el('h2', null, g.title));
      g.steps.forEach((s) => {
        const row = el('div', 'step'); const body = el('div');
        (s.parts || [{ text: s.text }]).forEach((p) => body.append(p.bold ? el('b', null, clean(p.text)) : document.createTextNode(clean(p.text))));
        row.append(el('div', 'num', String(++n)), body);
        tick(r.id, 's' + n, row); right.append(row);
      });
    });
    if (!n) right.append(el('div', 'msg', 'Für dieses Rezept liefert Cookidoo keine Schritte.'));
    main.replaceChildren(left, right);
  };
})();
