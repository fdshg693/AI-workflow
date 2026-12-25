async page => {
  // A dialog makes playwright-cli return without a result. Nobody answers it during a crawl.
  await page.context().addInitScript(() => {
    window.alert = () => {};
    window.confirm = () => false;
    window.prompt = () => null;
    window.print = () => {};
  });
  return {};
}
