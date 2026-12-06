/** Shared indoor corridor geometry. Keep a clear route through every cabin doorway. */
export const commonArea = { x: 0, y: 290, width: 960, height: 50 };
export const commonFurniture = [
  { cell: 12, x: 24, y: 292, w: 20, h: 16 }, // rover charging dock
  { cell: 5, x: 74, y: 282, w: 18, h: 28 },
  { cell: 4, x: 212, y: 290, w: 60, h: 20 },
  { cell: 6, x: 348, y: 288, w: 22, h: 20 },
  { cell: 7, x: 546, y: 288, w: 48, h: 22 },
  { cell: 5, x: 866, y: 280, w: 20, h: 30 },
  { cell: 4, x: 636, y: 320, w: 58, h: 18 },
  { cell: 13, x: 710, y: 320, w: 14, h: 18 },
  { cell: 15, x: 918, y: 312, w: 20, h: 26 },
] as const;
export const commonFootprints = commonFurniture.map(({ x, y, w, h }) => ({ x: x - 2, y: y + h - 7, w: w + 4, h: 9 }));
export const roverStops = [{ x: 924, y: 316 }, { x: 924, y: 324 }, { x: 34, y: 324 }, { x: 34, y: 316 }];
type Point = { x: number; y: number };
export type Rover = { pos: Point; next: number; direction: 'down' | 'right' | 'up' | 'left';
  state: 'cleaning' | 'waiting' | 'charging'; charge: number; wait: number };
export const createRover = (): Rover => ({ pos: { x: 34, y: 316 }, next: 0, direction: 'right', state: 'cleaning', charge: 0, wait: 0 });

/** The rover cleans both sides of the hall, yields to people, then returns to its dock. */
export function stepRover(rover: Rover, dt: number, people: Point[], still: boolean) {
  if (still) return;
  if (rover.charge > 0) {
    rover.charge = Math.max(0, rover.charge - dt); rover.state = 'charging'; return;
  }
  const goal = roverStops[rover.next], dx = goal.x - rover.pos.x, dy = goal.y - rover.pos.y, distance = Math.hypot(dx, dy);
  const step = Math.min(distance, Math.max(0, dt) * 28);
  const candidate = distance ? { x: rover.pos.x + dx / distance * step, y: rover.pos.y + dy / distance * step } : { ...goal };
  if (people.some(person => Math.hypot(person.x - candidate.x, person.y - candidate.y) < 20)) {
    rover.state = 'waiting'; rover.wait += dt;
    // An idle bot can remain in the hall. Turn around after yielding instead of waiting forever.
    if (rover.wait >= 2) { rover.next = dx >= 0 ? 2 : 0; rover.wait = 0; }
    return;
  }
  rover.wait = 0; rover.state = 'cleaning';
  if (distance) rover.direction = Math.abs(dx) >= Math.abs(dy) ? (dx > 0 ? 'right' : 'left') : dy > 0 ? 'down' : 'up';
  rover.pos = candidate;
  if (distance <= step) {
    rover.next = (rover.next + 1) % roverStops.length;
    if (!rover.next) { rover.charge = 6; rover.state = 'charging'; }
  }
}
