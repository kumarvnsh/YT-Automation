/** 32px atlases: columns are walk frames, rows are down / left / right / up. */
export type Direction = 'down' | 'left' | 'right' | 'up';
export type OfficeArt = Record<string, HTMLImageElement>;
export const spriteIds = ['jarvis', 'histold', 'shotsnip', 'debugandchill', 'operations'] as const;
export const roomAtlasIds = ['strategy-props', 'studio-props', 'operations-props', 'histold-props', 'shotsnip-props', 'debugandchill-props', 'common-props'] as const;
export const artUrl = (id: string) => new URL(`office/${id}.png`, document.baseURI).href;

export async function loadOfficeArt(): Promise<OfficeArt> {
  const entries = await Promise.all([...spriteIds, 'tiles', ...roomAtlasIds].map(id => new Promise<[string, HTMLImageElement]>((resolve, reject) => {
    const image = new Image();
    const size = id.endsWith('-props') ? 256 : 128;
    image.onload = () => image.naturalWidth === size && image.naturalHeight === size
      ? resolve([id, image]) : reject(new Error(`Invalid office atlas: ${id}`));
    image.onerror = () => reject(new Error(`Could not load office art: ${id}`));
    image.src = artUrl(id);
  })));
  return Object.fromEntries(entries);
}

export function drawSprite(c: CanvasRenderingContext2D, art: OfficeArt | null, id: string, x: number, y: number,
  direction: Direction, frame: number, seated: boolean, selected: boolean) {
  const image = art?.[id];
  c.save();
  c.fillStyle = '#17132340'; c.beginPath(); c.ellipse(Math.round(x), Math.round(y) + 1, 11, 3, 0, 0, Math.PI * 2); c.fill();
  if (image) {
    const row = ['down', 'left', 'right', 'up'].indexOf(direction);
    // A seated sprite keeps its head above the desk; the desk occludes the legs.
    c.imageSmoothingEnabled = false;
    c.drawImage(image, frame % 4 * 32, row * 32, 32, 32, Math.round(x) - 24, Math.round(y) - (seated ? 40 : 46), 48, 48);
  } else {
    c.fillStyle = '#c9a7ff'; c.fillRect(Math.round(x) - 5, Math.round(y) - 18, 10, 12);
  }
  if (selected) {
    c.strokeStyle = '#ffffff'; c.lineWidth = 1;
    c.strokeRect(Math.round(x) - 24.5, Math.round(y) - 47.5, 49, 49);
  }
  c.restore();
}

export function tile(c: CanvasRenderingContext2D, art: OfficeArt | null, index: number, x: number, y: number, w = 32, h = 32) {
  if (!art?.tiles) return;
  c.drawImage(art.tiles, index % 4 * 32, Math.floor(index / 4) * 32, 32, 32, Math.round(x), Math.round(y), w, h);
}

export function tileFloor(c: CanvasRenderingContext2D, art: OfficeArt | null, index: number, x: number, y: number, w: number, h: number) {
  if (!art?.tiles) return false;
  c.save(); c.beginPath(); c.rect(x, y, w, h); c.clip();
  for (let py = y; py < y + h; py += 32) for (let px = x; px < x + w; px += 32) tile(c, art, index, px, py);
  c.restore(); return true;
}

type Bounds = { x: number; y: number; w: number; h: number };
const propBounds = new WeakMap<HTMLImageElement, Bounds[]>();
/** Trim transparent cell padding once, then draw crisp prop art at the room's intended footprint. */
export function roomProp(c: CanvasRenderingContext2D, art: OfficeArt | null, atlas: typeof roomAtlasIds[number], index: number,
  x: number, y: number, w: number, h: number, fit: 'contain' | 'stretch' = 'contain'): Bounds | null {
  const image = art?.[atlas];
  if (!image) return null;
  let bounds = propBounds.get(image);
  if (!bounds) {
    const scratch = document.createElement('canvas'); scratch.width = scratch.height = 256;
    const context = scratch.getContext('2d')!; context.drawImage(image, 0, 0);
    const pixels = context.getImageData(0, 0, 256, 256).data;
    bounds = Array.from({ length: 16 }, (_, cell) => {
      const ox = cell % 4 * 64, oy = Math.floor(cell / 4) * 64;
      let left = 64, top = 64, right = 0, bottom = 0;
      for (let py = 0; py < 64; py++) for (let px = 0; px < 64; px++) if (pixels[((oy + py) * 256 + ox + px) * 4 + 3]) {
        left = Math.min(left, px); top = Math.min(top, py); right = Math.max(right, px + 1); bottom = Math.max(bottom, py + 1);
      }
      return { x: ox + left, y: oy + top, w: right - left, h: bottom - top };
    });
    propBounds.set(image, bounds);
  }
  const source = bounds[index];
  if (!source?.w || !source.h) return null;
  const ratio = Math.min(w / source.w, h / source.h);
  const dw = fit === 'stretch' ? w : Math.round(source.w * ratio), dh = fit === 'stretch' ? h : Math.round(source.h * ratio);
  const target = { x: Math.round(x + (w - dw) / 2), y: Math.round(y + h - dh), w: dw, h: dh };
  c.imageSmoothingEnabled = false;
  c.drawImage(image, source.x, source.y, source.w, source.h, target.x, target.y, target.w, target.h);
  return target;
}

// A small original 5x7 bitmap alphabet. No webfont loading, smoothing, or system-font fallback.
const glyphs: Record<string, string> = {
  A:'01110/10001/10001/11111/10001/10001/10001', B:'11110/10001/10001/11110/10001/10001/11110',
  C:'01111/10000/10000/10000/10000/10000/01111', D:'11110/10001/10001/10001/10001/10001/11110',
  E:'11111/10000/10000/11110/10000/10000/11111', F:'11111/10000/10000/11110/10000/10000/10000',
  G:'01111/10000/10000/10111/10001/10001/01111', H:'10001/10001/10001/11111/10001/10001/10001',
  I:'11111/00100/00100/00100/00100/00100/11111', J:'00111/00010/00010/00010/10010/10010/01100',
  K:'10001/10010/10100/11000/10100/10010/10001', L:'10000/10000/10000/10000/10000/10000/11111',
  M:'10001/11011/10101/10101/10001/10001/10001', N:'10001/11001/10101/10011/10001/10001/10001',
  O:'01110/10001/10001/10001/10001/10001/01110', P:'11110/10001/10001/11110/10000/10000/10000',
  Q:'01110/10001/10001/10001/10101/10010/01101', R:'11110/10001/10001/11110/10100/10010/10001',
  S:'01111/10000/10000/01110/00001/00001/11110', T:'11111/00100/00100/00100/00100/00100/00100',
  U:'10001/10001/10001/10001/10001/10001/01110', V:'10001/10001/10001/10001/10001/01010/00100',
  W:'10001/10001/10001/10101/10101/10101/01010', X:'10001/10001/01010/00100/01010/10001/10001',
  Y:'10001/10001/01010/00100/00100/00100/00100', Z:'11111/00001/00010/00100/01000/10000/11111',
  '0':'01110/10001/10011/10101/11001/10001/01110', '1':'00100/01100/00100/00100/00100/00100/01110',
  '2':'01110/10001/00001/00010/00100/01000/11111', '3':'11110/00001/00001/01110/00001/00001/11110',
  '4':'00010/00110/01010/10010/11111/00010/00010', '5':'11111/10000/10000/11110/00001/00001/11110',
  '6':'01110/10000/10000/11110/10001/10001/01110', '7':'11111/00001/00010/00100/01000/01000/01000',
  '8':'01110/10001/10001/01110/10001/10001/01110', '9':'01110/10001/10001/01111/00001/00001/01110',
  '&':'01100/10010/10100/01000/10101/10010/01101', '!':'00100/00100/00100/00100/00100/00000/00100',
  '·':'00000/00000/00000/00100/00000/00000/00000', '★':'00100/10101/01110/11111/01110/01010/10001',
  '-':'00000/00000/00000/11111/00000/00000/00000', '.':'00000/00000/00000/00000/00000/00100/00100',
};
export const pixelTextWidth = (text: string, scale = 1) => Math.max(0, text.length * 6 - 1) * scale;
export function pixelText(c: CanvasRenderingContext2D, text: string, x: number, y: number, color: string, scale = 1, align: 'left' | 'center' = 'center') {
  const start = Math.round(x - (align === 'center' ? pixelTextWidth(text, scale) / 2 : 0));
  const top = Math.round(y - 3.5 * scale);
  c.fillStyle = color;
  [...text.toUpperCase()].forEach((char, i) => {
    const glyph = glyphs[char === 'É' ? 'E' : char];
    if (glyph) glyph.split('/').forEach((row, py) => [...row].forEach((p, px) => {
      if (p === '1') c.fillRect(start + (i * 6 + px) * scale, top + py * scale, scale, scale);
    }));
    if (char === 'É') c.fillRect(start + (i * 6 + 3) * scale, top - 2 * scale, scale, scale);
  });
}
