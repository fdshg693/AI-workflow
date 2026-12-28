async page => {
  const args = __ARGS__;
  const sleep = ms => page.waitForTimeout(ms); // run-code has no setTimeout in playwright-cli 0.1.19
  const out = { views: {} };
  // Things a picture does not tell for sure: what is folded, how faint or small the text is.
  const measure = () => {
    const LIMIT = 5;
    const clean = (s, n = 60) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
    const seen = new Map();
    const shown = el => {
      if (!seen.has(el)) seen.set(el, el.checkVisibility({ visibilityProperty: true, opacityProperty: true }));
      return seen.get(el);
    };
    const top = r => Math.round(r.top + scrollY);
    const all = selector => [...document.querySelectorAll(selector)].filter(shown);
    const count = (el, selector) => el.querySelectorAll(selector).length;

    const folded = [];
    for (const el of all('details:not([open])')) {
      const head = el.querySelector(':scope > summary');
      if (!head || !shown(head)) continue;
      const style = getComputedStyle(head);
      folded.push({ text: clean(head.innerText), y: top(head.getBoundingClientRect()), mark: style.display === 'list-item' && style.listStyleType !== 'none',
        fields: count(el, 'input,textarea,select'), buttons: count(el, 'button'), links: count(el, 'a[href]') });
    }
    for (const el of all('[aria-expanded=false]')) {
      if (el.tagName === 'SUMMARY') continue;
      folded.push({ text: clean(el.getAttribute('aria-label') || el.innerText), y: top(el.getBoundingClientRect()), mark: null, fields: 0, buttons: 0, links: 0 });
    }

    // The canvas turns any CSS color into 0-255 values.
    const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const colors = new Map();
    const rgba = css => {
      if (!colors.has(css)) {
        ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = css; ctx.fillRect(0, 0, 1, 1);
        const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data; colors.set(css, [r, g, b, a / 255]);
      }
      return colors.get(css);
    };
    const over = (a, b) => [0, 1, 2].map(i => a[i] * a[3] + b[i] * (1 - a[3]));
    const light = c => { const [r, g, b] = c.map(v => (v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
    const backs = new Map();
    // null when a picture, a gradient or see-through parts make the background unknown.
    const back = el => {
      if (!el) return [255, 255, 255];
      if (!backs.has(el)) {
        const style = getComputedStyle(el), own = rgba(style.backgroundColor);
        let result = null;
        if (style.backgroundImage === 'none' && style.opacity === '1' && style.filter === 'none') {
          if (own[3] === 1) result = own.slice(0, 3);
          else { const under = back(el.parentElement); result = under && over(own, under); }
        }
        backs.set(el, result);
      }
      return backs.get(el);
    };
    const faint = new Map(), small = new Map();
    const add = (map, key, make) => { const hit = map.get(key); if (hit) hit.count++; else map.set(key, { ...make(), count: 1 }); };
    // Text cut off at the right edge of a box, and text that is underlined like a link but is not one.
    const cut = new Map(), dead = new Map();
    const cutter = el => {
      for (let p = el; p && p !== document.documentElement; p = p.parentElement) {
        const style = getComputedStyle(p);
        if (p !== el && style.overflowX !== 'visible') return p;
        if (/fixed|absolute/.test(style.position)) return null; // a menu waiting outside the screen
      }
      return null;
    };
    const underlined = el => { for (let p = el, i = 0; p && i < 3; p = p.parentElement, i++) if (getComputedStyle(p).textDecorationLine.includes('underline')) return true; return false; };
    const ACTIVE = 'a,button,summary,label,u,ins,abbr,[role=link],[role=button],[onclick]';
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let i = 0, node; i < 20000 && (node = walker.nextNode()); i++) {
      const el = node.parentElement, text = clean(node.data);
      if (!text || !el || /^(script|style|noscript|option)$/i.test(el.tagName) || !shown(el) || el.closest(':disabled,[aria-disabled=true]')) continue;
      const r = el.getBoundingClientRect();
      if (r.width <= 1 || r.height <= 1) continue;
      const style = getComputedStyle(el), size = parseFloat(style.fontSize);
      const box = cutter(el);
      if (box && (r.left + r.right) / 2 > box.getBoundingClientRect().right) {
        add(cut, box, () => ({ text, y: top(box.getBoundingClientRect()), scroll: /auto|scroll/.test(getComputedStyle(box).overflowX) }));
      }
      if (style.cursor !== 'pointer' && !el.closest(ACTIVE) && underlined(el)) add(dead, text, () => ({ text, y: top(r) }));
      if (size < 12) add(small, size, () => ({ size: Math.round(size * 10) / 10, text, y: top(r) }));
      const under = back(el), own = rgba(style.color);
      if (!under) continue;
      const [a, b] = [light(over(own, under)), light(under)], ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      const large = size >= 24 || (size >= 18.66 && +style.fontWeight >= 700);
      if (ratio < (large ? 3 : 4.5)) add(faint, [style.color, under, large].join(), () => ({ ratio: Math.floor(ratio * 10) / 10, need: large ? 3 : 4.5, text, y: top(r) }));
    }

    const tiny = [];
    for (const el of all('a[href],button,summary,select,input:not([type=hidden]),[role=button]')) {
      const r = el.getBoundingClientRect();
      if (r.width <= 1 || r.height <= 1 || (r.width >= 24 && r.height >= 24) || (el.labels && el.labels.length)) continue;
      // A link inside a sentence is as tall as its line; that is normal.
      if (getComputedStyle(el).display === 'inline' && clean(el.parentElement.innerText, 1000).length > clean(el.innerText, 1000).length) continue;
      tiny.push({ text: clean(el.getAttribute('aria-label') || el.innerText || el.value), width: Math.round(r.width), height: Math.round(r.height), y: top(r) });
    }
    const most = map => [...map.values()].sort((a, b) => b.count - a.count).slice(0, LIMIT);
    return { folded: folded.slice(0, 10), folded_count: folded.length, faint: most(faint), small: most(small), clipped: most(cut), dead: most(dead), tiny: tiny.slice(0, LIMIT), tiny_count: tiny.length };
  };
  for (const [view, size] of Object.entries(args.views)) {
    await page.setViewportSize(size);
    await sleep(300);
    // Scroll to the bottom first so that lazily loaded images appear in the full-page picture.
    await page.evaluate(async () => {
      for (let i = 0; i < 40 && scrollY + innerHeight < document.documentElement.scrollHeight - 1; i++) {
        scrollBy({ top: innerHeight, behavior: 'instant' });
        await new Promise(r => setTimeout(r, 80));
      }
      scrollTo({ top: 0, behavior: 'instant' });
    });
    await sleep(300);
    const facts = await page.evaluate(() => {
      const root = document.documentElement;
      const wide = root.scrollWidth - root.clientWidth;
      const label = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/)[0] : '');
      const over = wide > 1 ? [...document.body.querySelectorAll('*')].filter(el => el.getBoundingClientRect().right > root.clientWidth + 1).slice(0, 5).map(label) : [];
      return { height: root.scrollHeight, overflow_x: Math.max(0, wide), overflowing: over };
    });
    const measured = await page.evaluate(measure).catch(() => ({}));
    const height = Math.min(Math.max(facts.height, size.height), args.maxHeight);
    const common = { type: 'jpeg', quality: 80, animations: 'disabled', timeout: 30000 };
    await page.screenshot({ ...common, path: `${args.dir}/${view}.jpg` });
    await page.screenshot({ ...common, path: `${args.dir}/${view}-full.jpg`, fullPage: true, clip: { x: 0, y: 0, width: size.width, height } });
    out.views[view] = { ...facts, ...measured, cut: facts.height > args.maxHeight };
  }
  out.url = page.url();
  return out;
}
