import { roomProp, type OfficeArt } from './OfficeArt';

type Ctx = CanvasRenderingContext2D;
type Desk = { x: number; y: number; w: number };
export const channelAtlases = { histold: 'histold-props', shotsnip: 'shotsnip-props', debugandchill: 'debugandchill-props' } as const;
const deskArt = {
  jarvis: { atlas: 'strategy-props', desk: 0, chair: 1, monitor: 12 },
  operations: { atlas: 'operations-props', desk: 3, chair: 4, monitor: 5 },
  ...Object.fromEntries(Object.entries(channelAtlases).map(([id, atlas]) => [id, { atlas, desk: 0, chair: 1, monitor: 10 }])),
} as Record<string, { atlas: Parameters<typeof roomProp>[2]; desk: number; chair: number; monitor: number }>;
function softShadow(c: Ctx, x: number, y: number, w: number, h = 5) {
  c.save(); c.shadowColor = '#17132366'; c.shadowBlur = 7; c.shadowOffsetY = 2;
  c.fillStyle = '#17132330'; c.fillRect(x, y, w, h); c.restore();
}

/** Furniture keeps a clear central aisle and the existing desk / studio interaction anchors. */
export function drawRoomFixtures(c: Ctx, art: OfficeArt | null, collect?: { y: number; draw: () => void }[]) {
  const shadow = (...args: Parameters<typeof softShadow>) => { if (!collect) softShadow(...args); };
  const fixture = (...args: Parameters<typeof roomProp>) => {
    const [, , atlas, index, , y, , h] = args;
    const flat = atlas === 'strategy-props' ? [3, 9, 14].includes(index)
      : atlas === 'studio-props' ? [9, 11, 14].includes(index)
      : atlas === 'operations-props' ? [2, 13, 15].includes(index) : [6, 9, 15].includes(index);
    if (collect) { if (!flat) collect.push({ y: y + h, draw: () => { roomProp(...args); } }); }
    else if (flat) roomProp(...args);
  };
  // Each channel has a distinct research / editing / developer toolkit, with one real workstation.
  for (const [id, dx, dy] of [['histold', 0, 0], ['shotsnip', 632, 0], ['debugandchill', 0, 282]] as const) {
    const atlas = channelAtlases[id];
    fixture(c, art, atlas, 6, dx + 172, dy + 180, 104, 96, 'stretch');
    shadow(c, dx + 184, dy + 236, 80); fixture(c, art, atlas, 4, dx + 180, dy + 180, 88, 60, 'stretch');
    shadow(c, dx + 200, dy + 274, 38); fixture(c, art, atlas, 5, dx + 198, dy + 244, 42, 36);
    shadow(c, dx + 192, dy + 162, 70); fixture(c, art, atlas, 3, dx + 190, dy + 102, 72, 64);
    fixture(c, art, atlas, 7, dx + 270, dy + 194, 26, 64);
    fixture(c, art, atlas, 9, dx + (id === 'debugandchill' ? 268 : 242), dy + 62, id === 'debugandchill' ? 28 : 48, 30, 'stretch');
    shadow(c, dx + 40, dy + 270, 78); fixture(c, art, atlas, 12, dx + 40, dy + 230, 78, 42, 'stretch');
    fixture(c, art, atlas, 13, dx + 132, dy + 224, 28, 36);
    if (id !== 'debugandchill') fixture(c, art, atlas, 15, dx + 26, dy + 64, 36, 26, 'stretch');
  }
  // Jarvis: walnut and brass executive furniture, a planning wall and a small meeting area.
  fixture(c, art, 'strategy-props', 9, 374, 202, 208, 82, 'stretch');
  fixture(c, art, 'strategy-props', 3, 338, 66, 44, 62, 'stretch');
  shadow(c, 576, 174, 44); fixture(c, art, 'strategy-props', 6, 574, 100, 46, 78);
  shadow(c, 340, 193, 58); fixture(c, art, 'strategy-props', 10, 340, 150, 62, 46, 'stretch');
  fixture(c, art, 'strategy-props', 7, 596, 210, 24, 64);
  fixture(c, art, 'strategy-props', 14, 578, 66, 36, 28);
  for (const x of [400, 450, 500, 550]) fixture(c, art, 'strategy-props', 5, x, 210, 20, 26);
  shadow(c, 392, 270, 180); fixture(c, art, 'strategy-props', 4, 388, 232, 184, 42, 'stretch');
  for (const x of [414, 464, 514]) fixture(c, art, 'strategy-props', 5, x, 268, 20, 20);

  // Content studio: practical equipment around a pink cyclorama and a clear recording mark.
  fixture(c, art, 'studio-props', 11, 454, 448, 126, 64, 'stretch');
  fixture(c, art, 'studio-props', 9, 342, 380, 36, 44, 'stretch');
  fixture(c, art, 'studio-props', 9, 584, 378, 34, 30, 'stretch');
  shadow(c, 454, 440, 116); fixture(c, art, 'studio-props', 0, 452, 352, 120, 92, 'stretch');
  fixture(c, art, 'studio-props', 1, 394, 402, 34, 78);
  fixture(c, art, 'studio-props', 2, 590, 402, 34, 78);
  fixture(c, art, 'studio-props', 3, 490, 424, 44, 64);
  fixture(c, art, 'studio-props', 6, 502, 486, 22, 26);
  shadow(c, 499, 564, 32); fixture(c, art, 'studio-props', 4, 496, 516, 36, 50);
  shadow(c, 542, 568, 72); fixture(c, art, 'studio-props', 5, 540, 520, 76, 50, 'stretch');
  shadow(c, 342, 498, 42); fixture(c, art, 'studio-props', 13, 340, 450, 46, 50);
  fixture(c, art, 'studio-props', 8, 344, 396, 20, 42);
  fixture(c, art, 'studio-props', 8, 606, 410, 16, 36);
  fixture(c, art, 'studio-props', 7, 546, 464, 28, 38);
  shadow(c, 340, 560, 46); fixture(c, art, 'studio-props', 10, 338, 520, 50, 40, 'stretch');
  fixture(c, art, 'studio-props', 12, 396, 542, 34, 28);
  fixture(c, art, 'studio-props', 15, 582, 574, 30, 18);
  fixture(c, art, 'studio-props', 14, 578, 352, 48, 20, 'stretch');

  // Operations: a proper NOC, cable management and server hardware; the lower corner stays a café.
  fixture(c, art, 'operations-props', 13, 780, 446, 96, 44, 'stretch');
  fixture(c, art, 'operations-props', 2, 772, 348, 104, 36, 'stretch');
  shadow(c, 880, 432, 30); fixture(c, art, 'operations-props', 0, 878, 352, 34, 82, 'stretch');
  shadow(c, 916, 432, 30); fixture(c, art, 'operations-props', 1, 914, 352, 32, 82, 'stretch');
  fixture(c, art, 'operations-props', 6, 832, 408, 28, 40);
  fixture(c, art, 'operations-props', 7, 880, 450, 26, 54);
  fixture(c, art, 'operations-props', 15, 928, 342, 14, 22);
  shadow(c, 664, 556, 128); fixture(c, art, 'operations-props', 8, 660, 490, 136, 68, 'stretch');
  fixture(c, art, 'operations-props', 9, 800, 508, 30, 50);
  fixture(c, art, 'operations-props', 10, 824, 524, 34, 24, 'stretch');
  fixture(c, art, 'operations-props', 11, 874, 558, 34, 24, 'stretch');
  fixture(c, art, 'operations-props', 10, 784, 562, 32, 22, 'stretch');
  fixture(c, art, 'operations-props', 12, 916, 466, 30, 46);
  fixture(c, art, 'operations-props', 14, 922, 550, 22, 34);
}

export function drawRoomDesk(c: Ctx, art: OfficeArt | null, id: string, d: Desk): boolean {
  const skin = deskArt[id];
  if (!skin) return false;
  roomProp(c, art, skin.atlas, skin.desk, d.x, d.y, d.w, id === 'jarvis' ? 42 : 38, 'stretch');
  if (id in channelAtlases) roomProp(c, art, skin.atlas, 11, d.x + 6, d.y - 2, 22, 18);
  return !!art;
}
export function drawRoomChair(c: Ctx, art: OfficeArt | null, id: string, p: { x: number; y: number }): boolean {
  const skin = deskArt[id];
  if (!skin) return false;
  roomProp(c, art, skin.atlas, skin.chair, p.x - 13, p.y - 40, 26, 42);
  return !!art;
}
/** Keep the desk's live status inside the artwork's monitor instead of baking a fake status into art. */
export function drawRoomMonitor(c: Ctx, art: OfficeArt | null, id: string, d: Desk, status: string, time: number, color: string): boolean {
  const skin = deskArt[id];
  if (!skin) return false;
  const bounds = roomProp(c, art, skin.atlas, skin.monitor,
    d.x + d.w - 40, d.y - 24, 36, 34);
  if (!bounds) return false;
  if (status !== 'idle') {
    const x = Math.round(bounds.x + bounds.w * .13), y = Math.round(bounds.y + bounds.h * .15);
    const w = Math.round(bounds.w * .7), h = Math.round(bounds.h * .43);
    c.fillStyle = '#101826'; c.fillRect(x, y, w, h);
    c.fillStyle = color;
    if (status === 'uploading') c.fillRect(x + 2, y + 5, Math.max(2, Math.round((w - 4) * (time * .25 % 1))), 3);
    else for (let i = 0; i < 3; i++) c.fillRect(x + 2, y + 2 + i * 4, Math.min(w - 4, 5 + (i * 7 + Math.floor(time * 2)) % 15), 2);
  }
  return true;
}
