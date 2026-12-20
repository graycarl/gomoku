import { once } from 'node:events';
import { createServer } from 'node:http';
import { expect, test } from '@playwright/test';

test('the active worker repairs a missing offline asset when connectivity returns', async ({ page, context }) => {
  await page.goto('./');
  const status = page.locator('#offline-status');
  await expect(status).toHaveText('可离线');
  await context.setOffline(true);
  await page.evaluate(async () => {
    const [name] = await caches.keys();
    const cache = await caches.open(name);
    await cache.delete(new URL('./icons/icon-192.png', location.href));
    window.dispatchEvent(new Event('pageshow'));
  });
  await expect(status).toHaveText('离线未就绪');
  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await expect(status).toHaveText('可离线');
  expect(await page.evaluate(async () => Boolean(await caches.match('./icons/icon-192.png')))).toBe(true);
});

test('an integrity failure in a new service worker leaves the installed release playable', async ({ page, context, baseURL }) => {
  let brokenUpdate = false;
  let corruptFetches = 0;
  // Serve the actual build through an isolated origin. Page routing cannot
  // reliably intercept service worker installation requests in both engines.
  const proxy = createServer(async (request, reply) => {
    const url = new URL(baseURL);
    [url.pathname, url.search = ''] = request.url.split('?');
    try {
      if (brokenUpdate && url.pathname === '/gomoku/icons/icon-192.png') {
        corruptFetches++;
        reply.writeHead(200, { 'Content-Type': 'image/png' }).end('wrong bytes');
        return;
      }
      const upstream = await fetch(url, { signal: AbortSignal.timeout(10_000) });
      let body = Buffer.from(await upstream.arrayBuffer());
      if (brokenUpdate && url.pathname === '/gomoku/sw.js') {
        const version = /const CACHE_NAME = `\$\{CACHE_PREFIX\}[^`]+`;/;
        const original = body.toString();
        if (!version.test(original)) throw new Error('Service worker cache version not found');
        body = Buffer.from(original.replace(version, 'const CACHE_NAME = `${CACHE_PREFIX}broken-update`;'));
      }
      reply.writeHead(upstream.status, { 'Content-Type': upstream.headers.get('Content-Type') }).end(body);
    } catch {
      reply.writeHead(502).end();
    }
  });
  proxy.listen(0, '127.0.0.1');
  await once(proxy, 'listening');

  try {
    const origin = `http://127.0.0.1:${proxy.address().port}/gomoku/`;
    await page.goto(origin);
    await expect(page.locator('#offline-status')).toHaveText('可离线');
    const oldCacheKeys = await page.evaluate(() => caches.keys());
    expect(oldCacheKeys).toHaveLength(1);
    brokenUpdate = true;

    const update = await page.evaluate(async () => {
      const service = navigator.serviceWorker;
      const registration = await service.getRegistration();
      const oldController = service.controller;
      const candidateState = new Promise(resolve => {
        const timeout = setTimeout(() => resolve('timed out'), 12_000);
        registration.addEventListener('updatefound', () => {
          const candidate = registration.installing;
          function check() {
            if (!['redundant', 'installed', 'activated'].includes(candidate.state)) return;
            clearTimeout(timeout);
            candidate.removeEventListener('statechange', check);
            resolve(candidate.state);
          }
          candidate.addEventListener('statechange', check);
          check();
        }, { once: true });
      });
      await registration.update();
      return { candidate: await candidateState, oldController: service.controller === oldController };
    });
    expect(corruptFetches).toBeGreaterThan(0);
    expect(update).toEqual({ candidate: 'redundant', oldController: true });
    expect(await page.evaluate(() => caches.keys())).toEqual(oldCacheKeys);

    await page.close();
    await context.setOffline(true);
    const offline = await context.newPage();
    await offline.goto(origin);
    await expect(offline.locator('#offline-status')).toHaveText('可离线');
    await offline.locator('#board').press('Enter');
    await expect(offline.locator('#stones [data-color="w"][data-x="7"][data-y="5"]')).toHaveCount(1);
  } finally {
    await new Promise(resolve => {
      proxy.close(resolve);
      proxy.closeAllConnections();
    });
  }
});
