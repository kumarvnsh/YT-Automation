import type { OfficePoint as Point } from './OfficeEffects';
import { commonFootprints } from './OfficeCommonLayout';

const rooms = [
  { x: 12, y: 58, w: 304, h: 232 }, { x: 328, y: 58, w: 304, h: 232 }, { x: 644, y: 58, w: 304, h: 232 },
  { x: 12, y: 340, w: 304, h: 256 }, { x: 328, y: 340, w: 304, h: 256 }, { x: 644, y: 340, w: 304, h: 256 },
];
// Footprints (with a little clearance): front of desks, lounges, café and studio equipment.
const obstacles = [
  [36, 136, 92, 30], [428, 158, 104, 34], [668, 136, 92, 30], [36, 418, 92, 30], [668, 412, 92, 30],
  ...[[0, 0], [632, 0], [0, 282]].flatMap(([x, y]) => [
    [x + 176, y + 184, 96, 60], [x + 194, y + 246, 48, 38], [x + 186, y + 106, 80, 64],
    [x + 36, y + 252, 86, 24], [x + 128, y + 248, 36, 16], [x + 270, y + 252, 28, 12],
  ]),
  [384, 244, 192, 34], [336, 174, 70, 26], [570, 154, 54, 28], [592, 264, 32, 14],
  [656, 538, 144, 24], [798, 534, 34, 28], [876, 350, 72, 88], [914, 468, 34, 44],
  [830, 430, 34, 22], [876, 484, 34, 24], [918, 576, 30, 12],
  [448, 420, 128, 24], [500, 516, 32, 52], [536, 536, 84, 36], [336, 518, 54, 46],
  [336, 484, 54, 20], [392, 560, 42, 14], [392, 470, 40, 14], [588, 470, 40, 14], [542, 490, 36, 16],
];
export function walkable(p: Point) {
  if (p.x < 18 || p.x > 942 || p.y < 100 || p.y > 590) return false;
  if (commonFootprints.some(({ x, y, w, h }) => p.x >= x && p.x <= x + w && p.y >= y && p.y <= y + h)) return false;
  if (p.y >= 288 && p.y <= 340) return true;
  const room = rooms.find(r => p.x >= r.x + 7 && p.x <= r.x + r.w - 7 && p.y >= r.y && p.y <= r.y + r.h);
  if (!room) return false;
  // The raised walls of the lower rooms have a 72px doorway into the corridor.
  if (room.y === 340 && p.y < 380 && Math.abs(p.x - (room.x + room.w / 2)) > 28) return false;
  return !obstacles.some(([x, y, w, h]) => p.x >= x && p.x <= x + w && p.y >= y && p.y <= y + h);
}

/** Breadth-first search on the office's small 8px grid. Four neighbours prevent corner cutting. */
export function officeRoute(from: Point, to: Point): Point[] {
  const size = 8, columns = 120, rows = 75;
  const point = (id: number) => ({ x: id % columns * size + 4, y: Math.floor(id / columns) * size + 4 });
  const nearest = (p: Point) => {
    let best = -1, distance = Infinity;
    for (let y = Math.max(0, Math.floor(p.y / size) - 5); y <= Math.min(rows - 1, Math.floor(p.y / size) + 5); y++)
      for (let x = Math.max(0, Math.floor(p.x / size) - 5); x <= Math.min(columns - 1, Math.floor(p.x / size) + 5); x++) {
        const id = y * columns + x, q = point(id), d = Math.hypot(p.x - q.x, p.y - q.y);
        if (walkable(q) && d < distance) { best = id; distance = d; }
      }
    return best;
  };
  const start = nearest(from), end = nearest(to);
  if (start < 0 || end < 0) return [];
  const parents = new Int32Array(columns * rows).fill(-1), queue = [start]; parents[start] = start;
  for (let i = 0; i < queue.length && parents[end] < 0; i++) {
    const id = queue[i], x = id % columns, y = Math.floor(id / columns);
    for (const next of [x > 0 ? id - 1 : -1, x < columns - 1 ? id + 1 : -1, y > 0 ? id - columns : -1, y < rows - 1 ? id + columns : -1]) {
      if (next >= 0 && parents[next] < 0 && walkable(point(next))) { parents[next] = id; queue.push(next); }
    }
  }
  if (parents[end] < 0) return [];
  const path = [end]; for (let at = end; at !== start;) { at = parents[at]; path.push(at); }
  path.reverse();
  // Keep only turns, plus the exact destination anchor.
  return path.filter((id, i) => i === 0 || i === path.length - 1 || path[i + 1] - id !== id - path[i - 1]).map(point).concat([{ ...to }]);
}
