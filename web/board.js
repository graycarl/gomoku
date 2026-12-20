const SVG = 'http://www.w3.org/2000/svg';
const SIZE = 15;
const START = 46;
const STEP = 30;
const END = START + (SIZE - 1) * STEP;
const RADIUS = 13.4;
const ANIMATION_MS = 200;
const motion = matchMedia('(prefers-reduced-motion: reduce)');

const coordinate = (index) => START + index * STEP;
const column = (x) => String.fromCharCode(65 + x);
export const positionName = (x, y) => `${column(x)}${y + 1}`;

function svgElement(tag, attributes) {
  const element = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, value);
  }
  return element;
}

function setCenter(circle, x, y) {
  circle.setAttribute('cx', coordinate(x));
  circle.setAttribute('cy', coordinate(y));
}

export class BoardView {
  constructor(svg, announcePosition, play) {
    this.svg = svg;
    this.stones = svg.querySelector('#stones');
    this.marker = svg.querySelector('#last-ai-move');
    this.cursor = svg.querySelector('#board-cursor');
    this.enabled = false;
    this.position = [7, 7];
    this.occupied = new Map();
    this.frame = null;
    this.animatedStone = null;
    this.drawGrid();
    setCenter(this.cursor, ...this.position);

    svg.addEventListener('click', (event) => {
      if (!this.enabled) return;
      const position = this.hitTest(event.clientX, event.clientY);
      if (position) {
        this.moveCursor(...position);
        play(...position);
      }
    });
    svg.addEventListener('keydown', (event) => {
      if (!this.enabled || event.altKey || event.ctrlKey || event.metaKey) return;
      const [x, y] = this.position;
      switch (event.key) {
        case 'ArrowLeft': this.moveCursor(x - 1, y); break;
        case 'ArrowRight': this.moveCursor(x + 1, y); break;
        case 'ArrowUp': this.moveCursor(x, y - 1); break;
        case 'ArrowDown': this.moveCursor(x, y + 1); break;
        case 'Enter':
        case ' ':
          if (!event.repeat) play(x, y);
          break;
        default: return;
      }
      event.preventDefault();
      const color = this.colorAt(...this.position);
      announcePosition.textContent = `${positionName(...this.position)}，${color === 'b' ? '黑棋' : color === 'w' ? '白棋' : '空位'}`;
    });
  }

  drawGrid() {
    const labels = this.svg.querySelector('#board-labels');
    const stars = this.svg.querySelector('#board-stars');
    const lines = [];
    for (let i = 0; i < SIZE; i++) {
      const pixel = coordinate(i);
      lines.push(`M${START} ${pixel}H${END}M${pixel} ${START}V${END}`);
      for (const [x, y, label] of [
        [pixel, 29, column(i)], [pixel, 489, column(i)],
        [25, pixel + 4, i + 1], [487, pixel + 4, i + 1],
      ]) {
        const text = svgElement('text', { x, y });
        text.textContent = label;
        labels.append(text);
      }
    }
    this.svg.querySelector('#board-grid').setAttribute('d', lines.join(''));
    for (const [x, y] of [[3, 3], [11, 3], [7, 7], [3, 11], [11, 11]]) {
      stars.append(svgElement('circle', { cx: coordinate(x), cy: coordinate(y), r: 2.5 }));
    }
  }

  hitTest(clientX, clientY) {
    // Convert viewport coordinates to the SVG user space, including any
    // centering, CSS or viewBox scaling Safari applies to the board.
    const matrix = this.svg.getScreenCTM();
    if (!matrix) return null;
    const point = this.svg.createSVGPoint();
    point.x = clientX;
    point.y = clientY;
    const local = point.matrixTransform(matrix.inverse());
    const x = Math.round((local.x - START) / STEP);
    const y = Math.round((local.y - START) / STEP);
    return x >= 0 && x < SIZE && y >= 0 && y < SIZE ? [x, y] : null;
  }

  moveCursor(x, y) {
    const clamp = (index) => Math.max(0, Math.min(SIZE - 1, index));
    this.position = [clamp(x), clamp(y)];
    setCenter(this.cursor, ...this.position);
  }

  setEnabled(enabled) {
    this.enabled = enabled;
    this.svg.setAttribute('aria-disabled', String(!enabled));
  }

  colorAt(x, y) {
    return this.occupied.get(y * SIZE + x);
  }

  draw(moves, { animate = false, onComplete } = {}) {
    this.cancelAnimation();
    const stones = document.createDocumentFragment();
    this.occupied.clear();
    let latestWhite = null;
    let lastStone = null;
    for (const [i, [x, y]] of moves.entries()) {
      const color = i % 2 === 0 ? 'b' : 'w';
      const stone = svgElement('circle', {
        class: 'stone', r: RADIUS, 'data-x': x, 'data-y': y, 'data-color': color,
      });
      setCenter(stone, x, y);
      this.occupied.set(y * SIZE + x, color);
      stones.append(stone);
      if (color === 'w') latestWhite = [x, y];
      lastStone = stone;
    }
    this.stones.replaceChildren(stones);
    this.marker.toggleAttribute('hidden', !latestWhite);
    if (latestWhite) setCenter(this.marker, ...latestWhite);
    if (animate && lastStone) this.animate(lastStone, onComplete);
  }

  animate(stone, onComplete) {
    const duration = motion.matches ? 0 : ANIMATION_MS;
    const start = performance.now();
    this.animatedStone = stone;
    if (duration) stone.setAttribute('r', RADIUS * .75);
    const frame = (now) => {
      const fraction = duration ? Math.min(1, Math.max(0, (now - start) / duration)) : 1;
      stone.setAttribute('r', RADIUS * (1 - .25 * (1 - fraction) ** 2));
      if (fraction < 1) {
        this.frame = requestAnimationFrame(frame);
      } else if (onComplete) {
        // Give the final full-size stone a paint before opening the dialog.
        this.frame = requestAnimationFrame(() => {
          this.frame = this.animatedStone = null;
          onComplete();
        });
      } else {
        this.frame = this.animatedStone = null;
      }
    };
    this.frame = requestAnimationFrame(frame);
  }

  cancelAnimation() {
    if (this.frame !== null) cancelAnimationFrame(this.frame);
    this.animatedStone?.setAttribute('r', RADIUS);
    this.frame = this.animatedStone = null;
  }
}
