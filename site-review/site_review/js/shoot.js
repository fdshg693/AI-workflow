async page => {
  const args = __ARGS__;
  const sleep = ms => page.waitForTimeout(ms); // run-code has no setTimeout in playwright-cli 0.1.19
  const out = { views: {} };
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
    const height = Math.min(Math.max(facts.height, size.height), args.maxHeight);
    const common = { type: 'jpeg', quality: 80, animations: 'disabled', timeout: 30000 };
    await page.screenshot({ ...common, path: `${args.dir}/${view}.jpg` });
    await page.screenshot({ ...common, path: `${args.dir}/${view}-full.jpg`, fullPage: true, clip: { x: 0, y: 0, width: size.width, height } });
    out.views[view] = { ...facts, cut: facts.height > args.maxHeight };
  }
  out.url = page.url();
  return out;
}
