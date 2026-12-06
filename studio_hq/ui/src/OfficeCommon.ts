import { roomProp, type OfficeArt } from './OfficeArt';
import { commonArea, commonFurniture, type Rover } from './OfficeCommonLayout';
type Ctx = CanvasRenderingContext2D;
export function drawCommonFloor(c: Ctx, art: OfficeArt | null) {
  const { x, y, width, height } = commonArea;
  c.save(); c.beginPath(); c.rect(x, y, width, height); c.clip();
  c.fillStyle = '#e5d8c3'; c.fillRect(x, y, width, height);
  if (art?.['common-props']) {
    // Inset the generated texture's outermost pixels so transparent atlas padding cannot make seams.
    for (let py = y; py < y + height; py += 32) for (let px = x; px < x + width; px += 32)
      c.drawImage(art['common-props'], 2, 2, 60, 60, px, py, 32, 32);
  }
  c.fillStyle = '#c4af94'; c.fillRect(x, y, width, 2); c.fillRect(x, y + height - 2, width, 2);
  c.fillStyle = '#f7eddd'; c.fillRect(x, y + 2, width, 1);
  c.restore();
  for (const door of [164, 480, 796]) roomProp(c, art, 'common-props', 14, door - 27, 330, 54, 9, 'stretch');
}
export function commonDrawables(c: Ctx, art: OfficeArt | null): { y: number; draw: () => void }[] {
  return commonFurniture.map(prop => ({ y: prop.y + prop.h, draw: () => {
    c.save(); c.shadowColor = '#302b4038'; c.shadowBlur = 5; c.fillStyle = '#302b4025';
    c.fillRect(prop.x + 2, prop.y + prop.h - 2, prop.w - 4, 2); c.restore();
    roomProp(c, art, 'common-props', prop.cell, prop.x, prop.y, prop.w, prop.h, 'stretch');
  } }));
}
export function drawCleaningRover(c: Ctx, art: OfficeArt | null, rover: Rover, time: number) {
  const { x, y } = rover.pos;
  c.save(); c.fillStyle = '#302b4030'; c.beginPath(); c.ellipse(Math.round(x), Math.round(y) + 1, 10, 3, 0, 0, Math.PI * 2); c.fill();
  roomProp(c, art, 'common-props', { down: 8, right: 9, up: 10, left: 11 }[rover.direction], x - 11, y - 15, 22, 18);
  // A tiny activity light sits on the lidar; the rover itself comes from real sprite art.
  c.fillStyle = rover.state === 'charging' ? '#e2b46b' : rover.state === 'waiting' ? '#d5b7e9' : '#77dfc5';
  c.fillRect(Math.round(x) - 1, Math.round(y) - 11, 2, 1);
  if (rover.state === 'cleaning') {
    c.globalAlpha = .22; c.fillStyle = '#fffdf5';
    c.fillRect(Math.round(x) + (rover.direction === 'left' ? 9 : -10), Math.round(y) + 1, 2, Math.floor(time * 5) % 2 + 1);
  }
  c.restore();
}
