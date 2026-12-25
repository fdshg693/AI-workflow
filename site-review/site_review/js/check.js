async page => {
  const args = __ARGS__;
  const results = {};
  for (const url of args.urls) {
    if (args.interval) await page.waitForTimeout(args.interval);
    try {
      const r = await page.context().request.fetch(url, { method: 'HEAD', timeout: 8000, maxRedirects: 5 });
      results[url] = { status: r.status(), url: r.url(), content_type: r.headers()['content-type'] || '' };
      await r.dispose();
      if (r.status() === 429 || r.status() === 503) break;
    } catch (e) {
      results[url] = { error: String(e.message).split('\n')[0] };
    }
  }
  return results;
}
