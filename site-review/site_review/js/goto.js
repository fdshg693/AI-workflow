async page => {
  const args = __ARGS__;
  await page.goto(args.url, { waitUntil: 'commit', timeout: args.timeout });
  return {};
}
