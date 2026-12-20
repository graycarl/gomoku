# Browser integration tests

Build the PWA first from the repository root, then install and run the test-only
Playwright dependency (Node.js 20+):

```sh
uv run --locked python web/build.py  # add --offline if the downloads are already cached
cd web/tests
npm ci --cache .npm-cache
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.browsers"
npx --no-install playwright install chromium webkit
npm test
```

The test runner serves `dist/web/` with `uv` at `http://127.0.0.1:8000/gomoku/`,
or reuses an existing local preview on that URL. To run one engine, use
`npm test -- --project=chromium` or `npm test -- --project=webkit`. If using
matching browsers already installed in Playwright's default cache, omit the
`export` and browser installation step.

Both projects use an iPad viewport and touch input. The tests exercise the
built PWA, including a cold offline reopen before either engine has made a
move, persisted settings and game state, and a failed integrity check on a
service worker update. The center-opening reply fixtures are from the desktop
Python engines: model `(7, 5)` and search at depths 3 and 5 `(7, 9)` and `(8, 8)`,
respectively (zero-based coordinates).

Browser emulation does not validate the iPadOS Safari share sheet, home screen
installation, or on-device performance; those still need a real iPad.
