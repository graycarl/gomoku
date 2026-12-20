import { loadPyodide } from './runtime/pyodide.mjs';

let game;
let run;
let handling = false;
let replyFailed = false;

async function loadGame() {
  const indexURL = new URL('./runtime/', import.meta.url).href;
  const archive = fetch(new URL('./game.zip', import.meta.url)).then((response) => {
    if (!response.ok) throw new Error(`无法加载游戏资源（HTTP ${response.status}）`);
    return response.arrayBuffer();
  });
  const [pyodide, bytes] = await Promise.all([
    loadPyodide({ indexURL, packages: ['numpy'] }),
    archive,
  ]);
  pyodide.unpackArchive(bytes, 'zip');
  pyodide.runPython(`
import json
from gomoku.web_game import WebGame

def dispatch(game, request, progress):
    data = json.loads(request)
    action = data['action']
    result = {}
    match action:
        case 'init':
            if 'save' in data:
                try:
                    game.restore(data['save'])
                except ValueError:
                    result['warning'] = '本机存档无效，已从空棋盘开始。'
        case 'play':
            game.play(data['x'], data['y'])
        case 'undo':
            result['removed'] = game.undo()
        case 'discard':
            result['removed'] = game.cancel_reply()
        case 'reset':
            game.reset()
        case 'engine':
            game.select_engine(data['engine'])
        case 'depth':
            game.select_depth(data['depth'])
        case 'retry':
            result['elapsed'] = game.reply(progress)
        case _:
            raise ValueError('Unknown game action.')
    result['state'] = game.snapshot()
    return json.dumps(result, ensure_ascii=False)
`);
  game = pyodide.runPython('WebGame()');
  run = pyodide.globals.get('dispatch');
}

function sendError(id, error, retry = null) {
  // Avoid sending the whole Python traceback to the in-game log.
  const message = String(error?.message ?? error).trim().split('\n').at(-1);
  console.error(error);
  self.postMessage({ type: 'error', id, message, retry });
}

function reply(id) {
  replyFailed = false;
  try {
    const info = JSON.parse(run(game, '{"action":"retry"}', (nodes) => {
      self.postMessage({ type: 'progress', id, nodes });
    }));
    self.postMessage({ type: 'state', id, event: 'ai', ...info });
  } catch (error) {
    replyFailed = true;
    sendError(id, error, 'ai');
  }
}

async function handle(data) {
  const { id, action } = data;
  if (action === 'init') await loadGame();
  if (!run) throw new Error('游戏尚未加载。');
  if (action === 'retry') {
    reply(id);
    return;
  }
  if (action === 'discard' && !replyFailed) throw new Error('没有可撤回的 AI 回合。');

  const info = JSON.parse(run(game, JSON.stringify(data), null));
  if (action === 'discard') replyFailed = false;
  const event = { init: 'ready', play: 'player', discard: 'undo' }[action] ?? action;
  self.postMessage({ type: 'state', id, event, ...info });
  if ((action === 'play' || action === 'init') && info.state.phase === 'ai') reply(id);
}

self.addEventListener('message', async ({ data }) => {
  // The UI keeps a single request in flight, including the optional white reply.
  if (handling) return;
  handling = true;
  try {
    await handle(data);
  } catch (error) {
    sendError(data.id, error, data.action === 'init' ? 'init' : replyFailed ? 'ai' : null);
  } finally {
    handling = false;
  }
});
