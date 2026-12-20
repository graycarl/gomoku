import { BoardView, positionName } from './board.js';

const SAVE_KEY = 'gomoku.save.v1';
const ENGINE_NAMES = { model: '模型', search: '搜索' };
const COUNT = new Intl.NumberFormat('zh-Hans');
const byId = (id) => document.getElementById(id);

const status = byId('status');
const statusDetail = byId('status-detail');
const engine = byId('engine');
const depth = byId('depth');
const newGame = byId('new-game');
const undo = byId('undo');
const log = byId('game-log');
const logEntries = byId('log-entries');
const offlineStatus = byId('offline-status');
const errorPanel = byId('error-panel');
const errorMessage = byId('error-message');
const retryButton = byId('retry');
const discardButton = byId('discard');
const resetDialog = byId('reset-dialog');
const resultDialog = byId('result-dialog');
const engineErrorDialog = byId('engine-error-dialog');
const board = new BoardView(byId('board'), byId('board-position'), play);

let sequence = 0;
let worker = null;
let pending = null;
let current = null;
let initialized = false;
let failure = null;
let thinkingEntry = null;
let storageWarningShown = false;
let conflictWarningShown = false;
let storedSave = null;
let offlineMode = 'preparing';
let latestSave = readSave();

function logEntry(message, kind = '') {
  const follow = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
  const item = document.createElement('li');
  if (kind) item.dataset.kind = kind;
  item.textContent = message;
  logEntries.append(item);
  if (logEntries.childElementCount > 200) logEntries.firstElementChild.remove();
  if (follow) log.scrollTop = log.scrollHeight;
  return item;
}

function warnStorage() {
  if (storageWarningShown) return;
  storageWarningShown = true;
  logEntry('无法使用本机存储；当前仍可对弈，但重新打开后可能无法续局。', 'warning');
}

function readSave() {
  try {
    storedSave = localStorage.getItem(SAVE_KEY);
  } catch {
    warnStorage();
    return undefined;
  }
  if (storedSave === null) return undefined;
  try {
    return JSON.parse(storedSave);
  } catch {
    logEntry('本机存档已损坏，已从空棋盘开始。', 'warning');
    return undefined;
  }
}

function persist(save) {
  latestSave = save;
  try {
    const previous = localStorage.getItem(SAVE_KEY);
    const next = JSON.stringify(save);
    if (previous !== storedSave && previous !== next) {
      if (!conflictWarningShown) {
        logEntry('另一窗口已更新存档。此窗口可以继续对弈，但不会覆盖该存档；重新打开可读取最新存档。', 'warning');
        conflictWarningShown = true;
      }
      return;
    }
    if (previous !== next) localStorage.setItem(SAVE_KEY, next);
    storedSave = next;
  } catch {
    warnStorage();
  }
}

function showOfflineStatus() {
  const mode = offlineMode === 'ready' && !initialized ? 'preparing' : offlineMode;
  offlineStatus.dataset.mode = mode;
  setText(offlineStatus, mode === 'ready' ? '可离线'
    : mode === 'preparing' ? '正在准备离线…' : '离线未就绪');
}

function winnerText(winner) {
  return winner === 'b' ? '黑棋获胜！' : winner === 'w' ? '白棋获胜！' : '平局。';
}

function setText(element, message) {
  if (element.textContent !== message) element.textContent = message;
}

function idle() {
  return initialized && !pending && !failure?.retry && current.phase !== 'ai';
}

function renderControls() {
  const canAct = idle();
  board.setEnabled(canAct && current.phase === 'player');
  newGame.disabled = engine.disabled = !canAct;
  undo.disabled = !canAct || !current.canUndo;
  depth.disabled = !canAct || current.save.engine !== 'search';
  if (current) {
    engine.value = current.save.engine;
    depth.value = String(current.save.depth);
  }

  let phase = current?.phase ?? 'initializing';
  let message = '正在加载对局…';
  let detail = '';
  if (failure?.retry === 'init') {
    phase = 'error';
    message = '无法加载对局';
  } else if (!initialized) {
    phase = 'initializing';
  } else if (failure?.retry === 'ai') {
    phase = 'error';
    message = 'AI 落子失败';
  } else if (pending?.action === 'play' && current.phase === 'player') {
    message = '正在落子…';
  } else if (current.phase === 'ai') {
    message = 'AI 思考中…';
  } else if (current.phase === 'ended') {
    message = '对局结束';
    detail = winnerText(current.winner);
  } else {
    message = '轮到你（黑棋）';
  }
  status.dataset.phase = phase;
  setText(status, message);
  statusDetail.hidden = !detail;
  setText(statusDetail, detail);

  errorPanel.hidden = !failure;
  setText(errorMessage, failure?.message ?? '');
  retryButton.hidden = !failure?.retry;
  discardButton.hidden = failure?.retry !== 'ai';
  retryButton.textContent = failure?.retry === 'ai' ? '重试 AI' : '重试加载';
  showOfflineStatus();
}

function startThinking() {
  thinkingEntry = logEntry('AI 思考中…', 'thinking');
}

function finishThinking(message) {
  if (thinkingEntry) setText(thinkingEntry, message);
  else logEntry(message);
  thinkingEntry = null;
}

function showResult(winner) {
  if (current?.phase !== 'ended' || resultDialog.open) return;
  byId('result-message').textContent = winnerText(winner);
  resultDialog.showModal();
}

function receiveState({ state, event, elapsed, warning, removed }) {
  const previousCount = current?.save.moves.length ?? 0;
  current = state;
  if (event === 'ready') initialized = true;
  // A ready/player snapshot with phase 'ai' has a reply still in flight
  // on the same request ID; the Worker will post it without another command.
  if (state.phase !== 'ai') pending = null;
  persist(state.save);
  // The authoritative phase locks the board before drawing a terminal move.
  renderControls();

  const { moves, engine: selected, depth: selectedDepth } = state.save;
  if (warning) logEntry(`提示：${warning}`, 'warning');
  switch (event) {
    case 'ready':
      board.draw(moves);
      logEntry(moves.length
        ? `已恢复对局：${moves.length} 手，AI 使用${ENGINE_NAMES[selected]}引擎。`
        : `新一局：玩家执黑先手，AI 执白（${ENGINE_NAMES[selected]}）。`);
      if (state.phase === 'ai') startThinking();
      if (state.phase === 'ended') logEntry(`对局结束：${winnerText(state.winner)}`);
      break;
    case 'player':
      board.draw(moves);
      logEntry(`你在 ${positionName(...moves.at(-1))} 落下黑棋。`);
      if (state.phase === 'ai') startThinking();
      if (state.phase === 'ended') {
        logEntry(`对局结束：${winnerText(state.winner)}`);
        showResult(state.winner);
      }
      break;
    case 'ai':
      finishThinking(Number.isFinite(elapsed) ? `AI 用时 ${elapsed.toFixed(3)} 秒。` : 'AI 思考完成。');
      logEntry(`AI 在 ${positionName(...moves.at(-1))} 落下白棋。`);
      board.draw(moves, {
        animate: true,
        onComplete: state.phase === 'ended' ? () => showResult(state.winner) : undefined,
      });
      if (state.phase === 'ended') logEntry(`对局结束：${winnerText(state.winner)}`);
      break;
    case 'undo':
      board.draw(moves);
      logEntry(`悔棋：撤回 ${removed ?? previousCount - moves.length} 手，轮到黑棋。`);
      break;
    case 'reset':
      board.moveCursor(7, 7);
      board.draw(moves);
      logEntry(`新一局：玩家执黑先手，AI 执白（${ENGINE_NAMES[selected]}）。`);
      break;
    case 'engine':
      logEntry(`AI 引擎已切换为${ENGINE_NAMES[selected]}。`);
      break;
    case 'depth':
      logEntry(`搜索层级已设为 ${selectedDepth}。`);
      break;
  }
}

function receiveError({ message, retry }) {
  const action = pending.action;
  pending = null;
  if (thinkingEntry) finishThinking('AI 思考已中断。');
  const context = retry === 'ai' ? 'AI 落子失败'
    : action === 'init' ? '加载失败'
    : action === 'engine' ? '无法切换 AI 引擎' : '操作失败';
  failure = { message: `${context}：${message}`, retry };
  logEntry(failure.message, 'error');
  renderControls();
  if (action === 'engine' && !retry) {
    byId('engine-error-message').textContent = message;
    engineErrorDialog.showModal();
  }
}

function workerFailed(message) {
  worker?.terminate();
  worker = pending = null;
  initialized = false;
  board.cancelAnimation();
  if (thinkingEntry) finishThinking('AI 思考已中断。');
  failure = { message, retry: 'init' };
  logEntry(message, 'error');
  renderControls();
}

function send(action, fields = {}) {
  if (!worker || pending) return;
  const id = ++sequence;
  failure = null;
  pending = { id, action };
  if (action === 'retry') startThinking();
  renderControls();
  try {
    worker.postMessage({ id, action, ...fields });
  } catch (error) {
    workerFailed(`无法向对局工作线程发送请求：${error.message}`);
  }
}

function bootWorker() {
  worker?.terminate();
  worker = pending = null;
  initialized = false;
  failure = null;
  board.cancelAnimation();
  renderControls();
  try {
    const instance = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
    worker = instance;
    instance.addEventListener('message', ({ data }) => {
      if (worker !== instance || !pending || data?.id !== pending.id) return;
      if (data.type === 'state') receiveState(data);
      else if (data.type === 'error') receiveError(data);
      else if (data.type === 'progress' && thinkingEntry && Number.isFinite(data.nodes)) {
        setText(thinkingEntry, `AI 思考中… 已搜索 ${COUNT.format(data.nodes)} 个节点。`);
      }
    });
    instance.addEventListener('error', (event) => {
      if (worker !== instance) return;
      event.preventDefault();
      workerFailed(event.message ? `对局工作线程异常：${event.message}` : '无法运行对局工作线程，请重试。');
    });
    instance.addEventListener('messageerror', () => {
      if (worker === instance) workerFailed('无法读取对局工作线程的响应，请重试。');
    });
    send('init', latestSave === undefined ? {} : { save: latestSave });
  } catch (error) {
    workerFailed(`无法启动对局工作线程：${error.message}`);
  }
}

function play(x, y) {
  if (!idle() || current.phase !== 'player') return;
  if (board.colorAt(x, y)) {
    logEntry(`${positionName(x, y)} 已有棋子，请选择空位。`);
    return;
  }
  send('play', { x, y });
}

function changeBoard(action) {
  board.cancelAnimation();
  if (resultDialog.open) resultDialog.close();
  send(action);
}

newGame.addEventListener('click', () => {
  if (!idle()) return;
  if (current.phase !== 'ended' && current.save.moves.length) resetDialog.showModal();
  else changeBoard('reset');
});
resetDialog.addEventListener('submit', (event) => {
  if (event.submitter?.value === 'confirm' && idle()) changeBoard('reset');
});
undo.addEventListener('click', () => {
  if (idle() && current.canUndo) changeBoard('undo');
});
engine.addEventListener('change', () => {
  if (idle() && engine.value !== current.save.engine) send('engine', { engine: engine.value });
});
depth.addEventListener('change', () => {
  const value = Number(depth.value);
  if (idle() && current.save.engine === 'search' && value !== current.save.depth) {
    send('depth', { depth: value });
  }
});
retryButton.addEventListener('click', () => {
  if (pending) return;
  if (failure?.retry === 'ai') send('retry');
  else if (failure?.retry === 'init') bootWorker();
});
discardButton.addEventListener('click', () => {
  if (failure?.retry === 'ai') send('discard');
});

function registerOffline(startGame) {
  function unavailable() {
    offlineMode = 'unavailable';
    showOfflineStatus();
  }

  if (!('serviceWorker' in navigator)) {
    unavailable();
    startGame();
    return;
  }
  const service = navigator.serviceWorker;
  // Usually let the first installation download the files once, then boot the
  // AI from that cache. Don't make online play dependent on installation.
  const startupFallback = setTimeout(startGame, 15_000);
  function start() {
    clearTimeout(startupFallback);
    startGame();
  }
  let queriedController = null;
  let cancelQuery = null;

  function query() {
    cancelQuery?.();
    const controller = service.controller;
    if (controller !== queriedController) {
      offlineMode = 'preparing';
      showOfflineStatus();
    }
    queriedController = controller;
    if (!controller) return;

    const channel = new MessageChannel();
    const complete = (ready) => {
      cancelQuery?.();
      offlineMode = ready && controller === service.controller ? 'ready' : 'unavailable';
      showOfflineStatus();
    };
    const timeout = setTimeout(() => complete(false), 30_000);
    cancelQuery = () => {
      clearTimeout(timeout);
      channel.port1.onmessage = null;
      channel.port1.close();
      cancelQuery = null;
    };
    channel.port1.onmessage = ({ data }) => complete(data?.ready === true);
    try {
      controller.postMessage({ type: 'offline-status' }, [channel.port2]);
    } catch {
      channel.port2.close();
      complete(false);
    }
  }

  service.addEventListener('controllerchange', () => {
    query();
    if (service.controller) start();
  });
  window.addEventListener('pageshow', query);
  window.addEventListener('online', query);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') query();
  });
  query();
  if (service.controller) start();
  service.register('./sw.js').then((registration) => {
    const installer = registration.installing;
    if (installer) {
      function checkInstall() {
        if (installer.state === 'redundant' && !service.controller) {
          unavailable();
          start();
        }
      }
      installer.addEventListener('statechange', checkInstall);
      checkInstall();
    }
    query();
  }).catch(() => {
    if (!service.controller) unavailable();
    start();
  });
}

logEntry('正在加载对局…');
let started = false;
registerOffline(() => {
  if (started) return;
  started = true;
  bootWorker();
});
