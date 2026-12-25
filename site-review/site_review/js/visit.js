async page => {
  const args = __ARGS__;
  const errors = [];
  const add = (text, url) => {
    if (errors.length < 50 && !/\/favicon\.ico$/.test(url || '')) errors.push({ text: String(text).slice(0, 500), url: url || '' });
  };
  const onConsole = m => { if (m.type() === 'error') add(m.text(), m.location().url); };
  const onError = e => add(e.message, '');
  page.on('console', onConsole);
  page.on('pageerror', onError);
  const sleep = ms => page.waitForTimeout(ms); // run-code has no setTimeout in playwright-cli 0.1.19
  try {
    await page.setViewportSize(args.desktop);
    let response;
    try {
      response = await page.goto(args.url, { waitUntil: 'domcontentloaded', timeout: args.timeout });
    } catch (e) {
      const message = String(e.message).split('\n')[0];
      return { error: message, download: /Download is starting/i.test(e.message) };
    }
    // Links are drawn after loading: wait until their number and the text length stop changing.
    const deadline = Date.now() + args.maxWait;
    let last = '', since = Date.now();
    while (Date.now() < deadline && Date.now() - since < args.settle) {
      await sleep(200);
      const now = await page.evaluate(() => [location.href, document.querySelectorAll('a[href],iframe[src]').length,
        (document.body ? document.body.innerText : '').length].join(' ')).catch(() => 'navigating ' + Date.now());
      if (now !== last) { last = now; since = Date.now(); }
    }
    const settled = Date.now() - since >= args.settle;
    const collect = () => page.evaluate(() => {
      const clean = (s, n) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
      const all = (root, selector, out = []) => {
        for (const el of root.querySelectorAll('*')) {
          if (el.matches(selector)) out.push(el);
          if (el.shadowRoot) all(el.shadowRoot, selector, out);
        }
        return out;
      };
      const visible = el => {
        const r = el.getBoundingClientRect();
        // checkVisibility: what sits in a closed <details> still has a size
        return r.width > 0 && r.height > 0 && el.checkVisibility({ visibilityProperty: true });
      };
      const landmark = (el, selector) => { const hit = el.closest(selector); return hit && !hit.closest('main,article,section'); };
      const region = el => {
        if (landmark(el, 'header,[role=banner]')) return 'header';
        if (landmark(el, 'footer,[role=contentinfo]')) return 'footer';
        if (el.closest('nav,[role=navigation]')) return 'nav';
        if (el.closest('aside,[role=complementary]')) return 'aside';
        return 'main';
      };
      const name = el => {
        const img = el.querySelector && el.querySelector('img[alt],svg[aria-label]');
        return clean(el.getAttribute('aria-label') || el.innerText || el.getAttribute('title')
          || (img && (img.getAttribute('alt') || img.getAttribute('aria-label'))) || el.textContent || el.value, 120);
      };
      const links = [], states = [];
      let hashRoutes = 0;
      for (const el of all(document, 'a[href],area[href],iframe[src],frame[src]')) {
        const frame = /^i?frame$/i.test(el.tagName);
        const raw = el.getAttribute(frame ? 'src' : 'href');
        if (/^#(\/|!)/.test(raw)) hashRoutes++;
        if (/^(#|javascript:)/i.test(raw)) { if (/^(#$|javascript:)/i.test(raw) && visible(el)) states.push(name(el)); continue; }
        const r = el.getBoundingClientRect();
        links.push({ url: String(frame ? el.src : (el.href.baseVal !== undefined ? new URL(el.href.baseVal, document.baseURI).href : el.href)),
          text: frame ? clean(el.title, 120) : name(el), kind: frame ? 'frame' : 'a', region: region(el), visible: visible(el),
          first_view: visible(el) && r.top < innerHeight && r.bottom > 0,
          box: [r.x + scrollX, r.y + scrollY, r.width, r.height].map(Math.round) });
      }
      for (const el of all(document, 'button,[role=button],input[type=submit]')) if (visible(el)) states.push(name(el));
      // Shape of the page body without the shared shell, used to group pages made from one template.
      const main = document.querySelector('main,[role=main]') || document.body;
      const skeleton = new Set();
      const walk = (el, path, depth) => {
        for (const child of el.children) {
          if (/^(script|style|link|noscript|template|svg|br)$/i.test(child.tagName)) continue;
          if (main === document.body && child.matches('header,nav,footer,aside')) continue;
          const cls = typeof child.className === 'string' ? child.className.trim().split(/\s+/)[0] : '';
          const here = path + '>' + child.tagName.toLowerCase() + (cls && !/\d/.test(cls) ? '.' + cls : '');
          if (skeleton.size < 80) skeleton.add(here);
          if (depth < 4) walk(child, here, depth + 1);
        }
      };
      if (main) walk(main, '', 1);
      const headings = all(document, 'h1,h2,h3').filter(visible).map(h => ({ level: +h.tagName[1], text: clean(h.innerText, 120) }));
      for (const h of headings) skeleton.add('h' + h.level);
      const hidden = document.querySelector('meta[name=description]');
      return { title: clean(document.title, 200), description: clean(hidden && hidden.content, 300), content_type: document.contentType,
        headings: headings.slice(0, 40), text: clean(document.body && document.body.innerText, 20000),
        links: links.slice(0, 2000), states: [...new Set(states.filter(Boolean))].slice(0, 40),
        forms: document.forms.length, hash_routes: hashRoutes,
        has_password: all(document, 'input[type=password]').some(visible), skeleton: [...skeleton] };
    });
    let data;
    try { data = await collect(); } catch { await sleep(1000); data = await collect(); }
    return { ...data, status: response ? response.status() : null, response_url: response ? response.url() : args.url,
      url: page.url(), settled, errors };
  } finally {
    page.off('console', onConsole);
    page.off('pageerror', onError);
  }
}
