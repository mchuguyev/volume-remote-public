import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const html = readFileSync(new URL('../legacy-pages/index.html', import.meta.url), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const target = 'https://mchuguyev.github.io/volume-remote-public/';

for (const [name, suffix] of [
  ['plain page', ''],
  ['tunnel URL and version', '?api=https%3A%2F%2Fexample.invalid&v=4'],
  ['Telegram launch fragment', '?api=https%3A%2F%2Fexample.invalid#tgWebAppData=user%3D%257B%2522id%2522%253A111%257D&tgWebAppVersion=8.0&tgWebAppPlatform=ios'],
  ['encoded and repeated parameters', '?api=https%3A%2F%2Fexample.invalid&x=a%2Bb&x=a+b&empty=#tgWebAppData=a%253Db%2526c%253Dd'],
  ['untrusted query cannot override destination', '?redirect=https%3A%2F%2Fexample.invalid#https://example.invalid'],
]) {
  test(`redirect preserves ${name}`, () => {
    const original = new URL('https://mchuguyev.github.io/volume-remote-pages/' + suffix);
    const link = {};
    let replaced;
    vm.runInNewContext(script, {
      URL,
      document: { getElementById: () => link },
      window: { location: {
        search: original.search,
        hash: original.hash,
        replace: value => { replaced = value; },
      } },
    });
    assert.equal(replaced, target + original.search + original.hash);
    assert.equal(link.href, replaced);
  });
}
