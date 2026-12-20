import { expect, test } from '@playwright/test';

const SAVE_KEY = 'gomoku.save.v1';
const phase = page => page.locator('#status');
const board = page => page.locator('#board');
const stones = page => page.locator('#stones > circle');
const stone = (page, x, y, color) =>
  stones(page).and(page.locator(`[data-x="${x}"][data-y="${y}"][data-color="${color}"]`));
const engine = page => page.locator('#engine');
const depth = page => page.locator('#depth');
const restart = page => page.locator('#new-game');
const undo = page => page.locator('#undo');
const marker = page => page.locator('#last-ai-move');
const save = page => page.evaluate(key => JSON.parse(localStorage.getItem(key)), SAVE_KEY);

async function playerTurn(page) {
  await expect(phase(page)).toHaveAttribute('data-phase', 'player');
  await expect(board(page)).toBeEnabled();
}

async function tap(page, x, y) {
  await board(page).scrollIntoViewIfNeeded();
  const point = await board(page).evaluate((svg, [column, row]) => {
    const grid = svg.querySelector('#board-grid').getBBox();
    const last = Number(svg.dataset.size) - 1;
    const point = svg.createSVGPoint();
    point.x = grid.x + column * grid.width / last;
    point.y = grid.y + row * grid.height / last;
    const position = point.matrixTransform(svg.getScreenCTM());
    return { x: position.x, y: position.y };
  }, [x, y]);
  await page.touchscreen.tap(point.x, point.y);
}

async function expectMarker(page, white) {
  await expect(marker(page)).toBeVisible();
  for (const axis of ['cx', 'cy']) {
    await expect(marker(page)).toHaveAttribute(axis, await white.getAttribute(axis));
  }
}

async function expectLayout(page, landscape) {
  const field = await board(page).boundingBox();
  const controls = await page.locator('aside').boundingBox();
  const viewport = page.viewportSize();
  if (landscape) {
    expect(controls.x).toBeGreaterThan(field.x + field.width);
    expect(field.y + field.height).toBeLessThanOrEqual(viewport.height);
  } else {
    expect(controls.y).toBeGreaterThan(field.y + field.height);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(viewport.width);
}

test('iPad portrait and landscape: touch edges, occupied cells, two-move undo', async ({ page }) => {
  await page.goto('./');
  await playerTurn(page);
  await expect(board(page)).toHaveAttribute('data-size', '15');
  await expect(stones(page)).toHaveCount(0);
  await expect(undo(page)).toBeDisabled();
  await expect(engine(page)).toHaveValue('model');
  await expect(depth(page)).toHaveValue('5');
  await expect(depth(page)).toBeDisabled();
  await expectLayout(page, false);

  await tap(page, -0.8, 0); // SVG decoration, outside the first intersection's hit area.
  await tap(page, 0, 0);
  await expect(stone(page, 0, 0, 'b')).toHaveCount(1);
  await playerTurn(page);
  await expect(stones(page)).toHaveCount(2);
  const log = page.locator('#game-log').getByRole('listitem');
  const entries = await log.count();
  await tap(page, 0, 0);
  await expect(log).toHaveCount(entries + 1);
  await expect(stones(page)).toHaveCount(2);

  await page.setViewportSize({ width: 1080, height: 810 });
  await expectLayout(page, true);
  await tap(page, 14, 14);
  await expect(stone(page, 14, 14, 'b')).toHaveCount(1);
  await playerTurn(page);
  await expect(stones(page)).toHaveCount(4);
  await expectMarker(page, stones(page).last());
  await undo(page).click();
  await expect(stones(page)).toHaveCount(2);
  await expectMarker(page, stones(page).last());
  await undo(page).click();
  await expect(stones(page)).toHaveCount(0);
  await expect(marker(page)).toBeHidden();
  await expect(undo(page)).toBeDisabled();
});

test('cold offline reopen runs both desktop-parity openings without warming either engine', async ({ page, context, baseURL }) => {
  const response = await page.goto('./');
  expect(response.ok()).toBe(true);
  await expect(page.locator('#offline-status')).toHaveText('可离线');
  const scope = await page.evaluate(async () => (await navigator.serviceWorker.getRegistration()).scope);
  expect(scope).toBe(baseURL);
  await expect(stones(page)).toHaveCount(0);
  await page.close();

  await context.setOffline(true);
  const offline = await context.newPage();
  await offline.goto('./?offline');
  await expect(offline.locator('#offline-status')).toHaveText('可离线');
  // The service worker does not serve this uncached probe, even though the static host is still up.
  const reachedNetwork = await offline.evaluate(() =>
    fetch('./?network-probe', { cache: 'no-store' }).then(() => true, () => false));
  expect(reachedNetwork).toBe(false);

  const manifest = await offline.evaluate(async () => {
    const url = document.querySelector('link[rel="manifest"]').href;
    const { start_url, scope, display, icons } = await (await fetch(url)).json();
    const icon = await fetch(new URL(icons.find(icon => icon.sizes === '512x512').src, url));
    const appleIcon = await fetch(document.querySelector('link[rel="apple-touch-icon"]').href);
    return {
      start: new URL(start_url, url).href, scope: new URL(scope, url).href, display,
      icon: icon.ok, appleIcon: appleIcon.ok,
    };
  });
  expect(manifest).toEqual({ start: baseURL, scope: baseURL, display: 'standalone', icon: true, appleIcon: true });

  // Expected replies from the desktop engines on Board((15, 15)).add(7, 7).
  await tap(offline, 7, 7);
  await playerTurn(offline);
  await expect(stone(offline, 7, 5, 'w')).toHaveCount(1);
  await undo(offline).click();
  await expect(stones(offline)).toHaveCount(0);

  await engine(offline).selectOption('search');
  await expect(depth(offline)).toBeEnabled();
  await expect(depth(offline)).toHaveValue('5');
  await tap(offline, 7, 7);
  await playerTurn(offline);
  await expect(stone(offline, 8, 8, 'w')).toHaveCount(1);
  await depth(offline).selectOption('3');
  await expect(depth(offline)).toBeEnabled();
  await expect(depth(offline)).toHaveValue('3');
  await offline.close();

  const restored = await context.newPage();
  await restored.goto('./');
  await playerTurn(restored);
  expect(await save(restored)).toEqual({ version: 1, engine: 'search', depth: 3, moves: [[7, 7], [8, 8]] });
  await expect(engine(restored)).toHaveValue('search');
  await expect(depth(restored)).toHaveValue('3');
  await expect(stones(restored)).toHaveCount(2);
  await expectMarker(restored, stone(restored, 8, 8, 'w'));
});

test('WASM engines match desktop replies in midgame, a forced block, and a close model choice', async ({ page }) => {
  await page.goto('./');
  await playerTurn(page);
  const boards = [
    { moves: [[7, 7], [4, 5], [8, 7], [1, 14], [3, 3]], model: [6, 7], search: [4, 6] },
    { moves: [[5, 7], [0, 0], [6, 7], [0, 2], [8, 7], [0, 4], [9, 7]], model: [7, 7], search: [7, 7] },
    // The top two desktop model logits on this board differ by less than 0.0002.
    { moves: [[6, 7], [6, 10], [4, 9], [7, 5], [4, 6], [5, 10], [8, 10], [5, 4], [7, 9], [7, 4], [7, 6]], model: [5, 8], search: [3, 10] },
  ];
  for (const { moves, model, search } of boards) {
    const replies = await page.evaluate((moves) => Promise.all(['model', 'search'].map(engine => new Promise((resolve, reject) => {
      const worker = new Worker('./worker.js', { type: 'module' });
      worker.addEventListener('message', ({ data }) => {
        if (data.type === 'error') {
          worker.terminate();
          reject(new Error(data.message));
        } else if (data.event === 'ai') {
          worker.terminate();
          resolve(data.state.save.moves.at(-1));
        }
      });
      worker.addEventListener('error', (error) => {
        worker.terminate();
        reject(new Error(error.message));
      });
      worker.postMessage({ id: 1, action: 'init', save: { version: 1, moves, engine, depth: 5 } });
    }))), moves);
    expect(replies).toEqual([model, search]);
  }
});

test('pending save reloads one AI reply; busy and restart controls protect the board', async ({ page }) => {
  await page.addInitScript(() => {
    const DedicatedWorker = window.Worker;
    window.Worker = class extends DedicatedWorker {
      constructor(...args) {
        super(...args);
        // Use the real worker and save path. Drop the reply in this document only
        // to make reload-before-reply deterministic even on a very fast machine.
        this.addEventListener('message', event => {
          if (window.dropAiReply && event.data.event === 'ai') event.stopImmediatePropagation();
        });
      }
    };
  });
  await page.goto('./');
  await playerTurn(page);
  await engine(page).selectOption('search');
  await expect(depth(page).locator('option')).toHaveText(['1', '2', '3', '4', '5']);
  await depth(page).selectOption('3');
  await expect(depth(page)).toHaveValue('3');
  await expect(depth(page)).toBeEnabled();
  await page.evaluate(() => { window.dropAiReply = true; });
  await tap(page, 7, 7);
  await expect(phase(page)).toHaveAttribute('data-phase', 'ai');
  for (const control of [board(page), engine(page), depth(page), restart(page), undo(page)]) {
    await expect(control).toBeDisabled();
  }
  await expect(page.locator('#game-log [data-kind="thinking"]')).toContainText('节点');
  await tap(page, 7, 8);
  expect(await save(page)).toEqual({ version: 1, engine: 'search', depth: 3, moves: [[7, 7]] });

  await page.reload();
  await playerTurn(page);
  await expect(stones(page)).toHaveCount(2);
  await expect(stone(page, 7, 9, 'w')).toHaveCount(1);
  expect(await save(page)).toEqual({ version: 1, engine: 'search', depth: 3, moves: [[7, 7], [7, 9]] });

  await engine(page).selectOption('model');
  await expect(depth(page)).toBeDisabled();
  await expect(engine(page)).toHaveValue('model');
  await engine(page).selectOption('search');
  await expect(depth(page)).toBeEnabled();
  await expect(depth(page)).toHaveValue('3');
  await restart(page).click();
  await expect(page.locator('#reset-dialog')).toBeVisible();
  await page.locator('#cancel-reset').click();
  await expect(page.locator('#reset-dialog')).toBeHidden();
  await expect(stones(page)).toHaveCount(2);
  await restart(page).click();
  await page.locator('#confirm-reset').click();
  await expect(stones(page)).toHaveCount(0);
  await playerTurn(page);
  expect(await save(page)).toEqual({ version: 1, engine: 'search', depth: 3, moves: [] });
});

test('an older window cannot overwrite a game saved by another window', async ({ page, context }) => {
  await page.goto('./');
  await playerTurn(page);
  const stale = await context.newPage();
  await stale.goto('./');
  await playerTurn(stale);

  await tap(page, 7, 7);
  await playerTurn(page);
  const updated = await save(page);
  expect(updated.moves).toHaveLength(2);
  await engine(stale).selectOption('search');
  await expect(depth(stale)).toBeEnabled();
  await expect(stale.locator('#game-log [data-kind="warning"]')).toContainText('另一窗口');
  expect(await save(stale)).toEqual(updated);

  await stale.reload();
  await playerTurn(stale);
  await expect(stones(stale)).toHaveCount(2);
});

function drawMoves() {
  // A full board with no five in a row, even diagonally.
  const black = [], white = [];
  for (let y = 0; y < 15; y++) {
    for (let x = 0; x < 15; x++) ((x + 2 * y) % 4 < 2 ? black : white).push([x, y]);
  }
  return { moves: white.flatMap((cell, i) => [black[i], cell]), finish: black.at(-1) };
}

for (const [outcome, message] of [['black win', '黑棋'], ['white win', '白棋'], ['draw', '平局']]) {
  test(`${outcome}: modal, terminal reload, undo`, async ({ page }) => {
    const blackWins = outcome === 'black win';
    const whiteWins = outcome === 'white win';
    const { moves, finish } = outcome === 'draw' ? drawMoves() : {
      moves: Array.from({ length: 4 }, (_, x) =>
        blackWins ? [[x, 0], [14, 2 * x]] : [[14, 2 * x], [x, 0]]).flat(),
      finish: blackWins ? [4, 0] : [14, 8],
    };
    const terminal = whiteWins ? [...moves, finish, [4, 0]] : [...moves, finish];
    const initial = { version: 1, engine: 'search', depth: 1, moves };
    await page.addInitScript(({ key, initial }) => {
      if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(initial));
    }, { key: SAVE_KEY, initial });
    await page.goto('./');
    await playerTurn(page);
    if (whiteWins) {
      await page.evaluate(() => {
        const stones = document.querySelector('#stones');
        const dialog = document.querySelector('#result-dialog');
        const observer = new MutationObserver(() => {
          if (stones.childElementCount !== 10) return;
          const final = stones.lastElementChild;
          const normal = final.previousElementSibling.getAttribute('r');
          window.whiteWinAnimated = !dialog.open && Number(final.getAttribute('r')) < Number(normal);
          observer.disconnect();
        });
        observer.observe(stones, { childList: true });
      });
    }
    await tap(page, ...finish);
    await expect(page.locator('#result-dialog')).toBeVisible();
    await expect(page.locator('#result-message')).toContainText(message);
    if (whiteWins) expect(await page.evaluate(() => window.whiteWinAnimated)).toBe(true);
    await expect(phase(page)).toHaveAttribute('data-phase', 'ended');
    await page.locator('#close-result').click();

    await page.reload();
    await expect(phase(page)).toHaveAttribute('data-phase', 'ended');
    await expect(page.locator('#status-detail')).toContainText(message);
    await expect(board(page)).toBeDisabled();
    await tap(page, 7, 7);
    await expect(stones(page)).toHaveCount(terminal.length);
    expect(await save(page)).toEqual({ ...initial, moves: terminal });
    await undo(page).click();
    await playerTurn(page);
    await expect(stones(page)).toHaveCount(moves.length);
    expect(await save(page)).toEqual(initial);
  });
}
