async page => {
  // The profile keeps its HTTP cache between crawls. Without this, a crawl after a deploy can show the old site.
  // Cookies stay, so the login stays.
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Network.clearBrowserCache');
  await cdp.detach();
  // A dialog makes playwright-cli return without a result. Nobody answers it during a crawl.
  await page.context().addInitScript(() => {
    window.alert = () => {};
    window.confirm = () => false;
    window.prompt = () => null;
    window.print = () => {};
  });
  return {};
}
