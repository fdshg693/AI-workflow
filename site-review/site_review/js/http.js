async page => {
  const args = __ARGS__;
  // Uses the cookies of the browser, so pages behind a login do not look like redirects.
  try {
    const r = await page.context().request.fetch(args.url, { timeout: args.timeout, maxRedirects: 5 });
    const body = (await r.text()).slice(0, 2000000);
    const result = { status: r.status(), url: r.url(), content_type: r.headers()['content-type'] || '', body };
    await r.dispose();
    return result;
  } catch (e) {
    return { error: String(e.message).split('\n')[0] };
  }
}
