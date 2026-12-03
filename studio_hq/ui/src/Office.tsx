import { useEffect, useMemo, useRef, useState } from 'react';
import type { BotChannel, BotWorkspace } from './Bots';
import type { Send } from './Controls';
import { GrowthLabs, type GrowthView } from './GrowthLab';

/**
 * The bot office: a small pixel-art floor where every bot has a desk in its channel's room.
 * Bots with work sit at their desk (monitor colour = state); idle bots wander to the lounge and kitchen.
 * Drawn procedurally on one canvas; names and status chips are HTML on top so they stay sharp and clickable.
 */

type Time = (value: string | null) => string;
type ChannelId = 'histold' | 'shotsnip' | 'debugandchill';
type Task = BotChannel['tasks'][number];
type Status = 'working' | 'approval' | 'alert' | 'error' | 'queued' | 'idle';
type Point = { x: number; y: number };

const W = 960, H = 600, CORRIDOR = 312;
const channelName: Record<ChannelId, string> = { histold: 'Histold', shotsnip: 'Shotsnip', debugandchill: 'Debug and Chill' };
const channelColor: Record<ChannelId, string> = { histold: '#7fb0ff', shotsnip: '#ffcf35', debugandchill: '#4fd8c4' };
const statusLabel: Record<Status, string> = { working: 'Working', approval: 'Needs your decision', alert: 'Problem found',
  error: 'Last run failed', queued: 'Queued', idle: 'On a break' };
const statusTone: Record<Status, string> = { working: 'good', approval: 'warn', alert: 'warn', error: 'warn', queued: 'neutral', idle: 'neutral' };
const screen: Record<Status, string> = { working: '#43e97b', approval: '#ffb300', alert: '#ff7043', error: '#ff5252', queued: '#4fc3f7', idle: '#263238' };

type Room = { id: string; x: number; y: number; w: number; h: number; label: string; color: string; top: boolean };
const rooms: Room[] = [
  { id: 'histold', x: 12, y: 44, w: 304, h: 240, label: 'HISTOLD', color: channelColor.histold, top: true },
  { id: 'command', x: 328, y: 44, w: 304, h: 240, label: 'COMMAND', color: '#c9a7ff', top: true },
  { id: 'shotsnip', x: 644, y: 44, w: 304, h: 240, label: 'SHOTSNIP', color: channelColor.shotsnip, top: true },
  { id: 'debugandchill', x: 12, y: 340, w: 304, h: 256, label: 'DEBUG & CHILL', color: channelColor.debugandchill, top: false },
  { id: 'lounge', x: 328, y: 340, w: 304, h: 256, label: 'LOUNGE', color: '#ff8fb1', top: false },
  { id: 'ops', x: 644, y: 340, w: 304, h: 256, label: 'OPS & KITCHEN', color: '#ff9f5a', top: false },
];

type Desk = { x: number; y: number; w: number; boss?: boolean };
/** Each bot's own desk; the seat is where its feet go, just behind the desk top. */
const homes: Record<string, Desk> = {
  jarvis: { x: 430, y: 118, w: 100, boss: true },
  histold: { x: 44, y: 112, w: 76 },
  shotsnip: { x: 676, y: 112, w: 76 },
  debugandchill: { x: 44, y: 410, w: 76 },
  operations: { x: 676, y: 400, w: 76 },
};
const spareDesks: Desk[] = [
  { x: 196, y: 112, w: 76 }, { x: 44, y: 200, w: 76 }, { x: 196, y: 200, w: 76 },
  { x: 828, y: 112, w: 76 }, { x: 676, y: 200, w: 76 }, { x: 828, y: 200, w: 76 },
  { x: 196, y: 410, w: 76 }, { x: 44, y: 500, w: 76 }, { x: 196, y: 500, w: 76 },
];
const seat = (desk: Desk): Point => ({ x: desk.x + (desk.boss ? 34 : 26), y: desk.y + 4 });

/** Break spots, ordered so neighbours in the list are in different corners (name tags never pile up). */
const spots: Point[] = [
  { x: 410, y: 404 }, { x: 700, y: 584 }, { x: 568, y: 528 }, { x: 300, y: 316 }, { x: 914, y: 584 },
  { x: 550, y: 404 }, { x: 392, y: 528 }, { x: 610, y: 322 }, { x: 858, y: 584 }, { x: 590, y: 446 },
];

type Look = { skin: string; hair: string; shirt: string; pants: string; hat?: string };
const looks: Record<string, Look> = {
  jarvis: { skin: '#f1c27d', hair: '#3e2723', shirt: '#6a4c93', pants: '#263238', hat: '#c9a7ff' },
  histold: { skin: '#e0ac69', hair: '#212121', shirt: '#3f6fd8', pants: '#37474f' },
  shotsnip: { skin: '#c68642', hair: '#5d4037', shirt: '#e0a800', pants: '#3e2723' },
  debugandchill: { skin: '#ffdbac', hair: '#ff7043', shirt: '#1aa595', pants: '#263238' },
  operations: { skin: '#8d5524', hair: '#111111', shirt: '#ef6c00', pants: '#455a64' },
};
const fallbackLook: Look = { skin: '#f1c27d', hair: '#424242', shirt: '#78909c', pants: '#37474f' };

export type OfficeBot = { id: string; name: string; role: string; mission: string; status: Status; channel: ChannelId | null;
  chip: string; task: (Task & { channel: ChannelId }) | null; lastDone: (Task & { channel: ChannelId }) | null;
  decisions: number; problems: number; routines: { channel: ChannelId; interval: number; next_at: string | null }[] };

const DAY = 86400000;

/** One entry per bot across all channels, with what it is doing right now. */
export function officeBots(data: BotWorkspace): OfficeBot[] {
  const map = new Map<string, OfficeBot>();
  const focus = new Map<string, ChannelId>(); // where a bot's waiting decision or problem lives
  for (const channel of ['histold', 'shotsnip', 'debugandchill'] as const) {
    const view = data.channels[channel];
    if (!view) continue;
    for (const bot of view.bots) if (!map.has(bot.id)) map.set(bot.id, { ...bot, status: 'idle', channel: null, chip: '', task: null,
      lastDone: null, decisions: 0, problems: 0, routines: [] });
    for (const bot of view.bots) {
      const row = map.get(bot.id)!;
      const tasks = view.tasks.filter(task => task.bot === bot.id).map(task => ({ ...task, channel }));
      const newer = (a: Task | null, b: Task) => !a || (b.updated ?? '') > (a.updated ?? '');
      const running = tasks.find(task => task.status === 'running');
      const queued = tasks.find(task => task.status === 'queued');
      if (running && (row.task?.status !== 'running')) row.task = running;
      else if (queued && !row.task) row.task = queued;
      const done = tasks.find(task => task.status === 'completed' && task.has_report);
      if (done && newer(row.lastDone, done)) row.lastDone = done;
      const latest = tasks[0];
      if (latest && ['failed', 'interrupted'].includes(latest.status) && Date.now() - Date.parse(latest.updated ?? '') < DAY && !row.task)
        row.task = latest;
      const pending = view.decisions.filter(item => item.bot === bot.id && item.status === 'pending').length;
      const problems = bot.id === 'operations' ? view.problems.length : 0;
      if ((pending || problems) && !focus.has(bot.id)) focus.set(bot.id, channel);
      row.decisions += pending; row.problems += problems;
      const routine = view.routines.find(item => item.bot === bot.id && item.interval > 0);
      if (routine) row.routines.push({ channel, interval: routine.interval, next_at: routine.next_at });
    }
  }
  const order = ['jarvis', 'histold', 'shotsnip', 'debugandchill', 'operations'];
  return [...map.values()].map(bot => {
    const task = bot.task;
    let status: Status = 'idle';
    if (task?.status === 'running') status = 'working';
    else if (bot.decisions) status = 'approval';
    else if (bot.problems) status = 'alert';
    else if (task && ['failed', 'interrupted'].includes(task.status)) status = 'error';
    else if (task?.status === 'queued') status = 'queued';
    const channel = (['working', 'queued', 'error'].includes(status) ? task!.channel : null) ?? focus.get(bot.id) ?? task?.channel ?? (bot.id in channelColor ? bot.id as ChannelId : null);
    const chip = status === 'working' ? (task!.stage || 'Working') : status === 'approval' ? bot.decisions + ' decision' + (bot.decisions > 1 ? 's' : '') + ' for you'
      : status === 'alert' ? bot.problems + ' open problem' + (bot.problems > 1 ? 's' : '') : status === 'error' ? 'Run ' + task!.status
      : status === 'queued' ? 'Waiting for a free slot' : '';
    return { ...bot, status, channel, chip };
  }).sort((a, b) => (order.indexOf(a.id) + 99) % 99 - (order.indexOf(b.id) + 99) % 99);
}

/* ---------- drawing ---------- */

type Ctx = CanvasRenderingContext2D;
const rect = (c: Ctx, x: number, y: number, w: number, h: number, color: string) => { c.fillStyle = color; c.fillRect(Math.round(x), Math.round(y), w, h); };

function box(c: Ctx, x: number, y: number, w: number, h: number, top: string, face: string, depth = 6) {
  rect(c, x + 2, y + h + depth - 1, w - 2, 3, 'rgba(0,0,0,.18)');
  rect(c, x, y, w, h, top);
  rect(c, x, y, w, 1, 'rgba(255,255,255,.25)');
  rect(c, x, y + h, w, depth, face);
}

function plant(c: Ctx, x: number, y: number) {
  rect(c, x - 6, y - 8, 12, 10, '#b5653a'); rect(c, x - 6, y - 8, 12, 2, '#d4825a');
  for (const [dx, dy, s] of [[-7, -18, 7], [0, -24, 8], [5, -17, 7], [-3, -14, 6]]) rect(c, x + dx, y + dy, s, s, dy < -20 ? '#4caf50' : '#2e7d32');
}

function desk(c: Ctx, d: Desk, monitor: string, t: number, working: boolean) {
  const h = d.boss ? 30 : 24;
  box(c, d.x, d.y, d.w, h, d.boss ? '#8d6e63' : '#a1887f', d.boss ? '#5d4037' : '#795548', 10);
  rect(c, d.x + 3, d.y + h + 10, 3, 4, '#4e342e'); rect(c, d.x + d.w - 6, d.y + h + 10, 3, 4, '#4e342e');
  if (d.boss) rect(c, d.x, d.y + h + 3, d.w, 2, '#ffd54f');
  // monitor on the right, keyboard in front of the seat
  const mx = d.x + d.w - 30, my = d.y - 14;
  rect(c, mx + 10, my + 18, 6, 6, '#37474f');
  rect(c, mx - 1, my - 1, 28, 21, '#263238');
  rect(c, mx + 1, my + 1, 24, 17, monitor);
  if (monitor !== screen.idle) {
    rect(c, mx + 1, my + 1, 24, 17, 'rgba(255,255,255,.08)');
    const lines = working ? 4 : 2;
    for (let i = 0; i < lines; i++) {
      const len = working ? 6 + ((Math.floor(t * 3) + i * 5) % 14) : 12;
      rect(c, mx + 4, my + 4 + i * 4, len, 2, 'rgba(0,0,0,.35)');
    }
  }
  rect(c, d.x + 12, d.y + 8, 26, 6, '#cfd8dc'); rect(c, d.x + 12, d.y + 8, 26, 1, '#eceff1');
  rect(c, d.x + 6, d.y + 4, 4, 6, '#eceff1'); // mug
  if (d.boss) { rect(c, d.x + 46, d.y + 6, 10, 12, '#fffde7'); rect(c, d.x + 48, d.y + 9, 6, 1, '#90a4ae'); rect(c, d.x + 48, d.y + 12, 6, 1, '#90a4ae'); }
}

function chair(c: Ctx, p: Point, color = '#37474f') {
  rect(c, p.x - 10, p.y - 30, 20, 20, color);
  rect(c, p.x - 10, p.y - 30, 20, 2, 'rgba(255,255,255,.18)');
}

function person(c: Ctx, p: Point, look: Look, opts: { seated: boolean; walk: number; type: number; selected: boolean; dim: boolean }) {
  const x = Math.round(p.x), y = Math.round(p.y);
  c.globalAlpha = opts.dim ? .55 : 1;
  if (!opts.seated) {
    c.fillStyle = 'rgba(0,0,0,.22)'; c.beginPath(); c.ellipse(x, y, 9, 3, 0, 0, Math.PI * 2); c.fill();
    const step = Math.sin(opts.walk) * 2;
    rect(c, x - 5, y - 9 + Math.max(0, step), 4, 9 - Math.max(0, step), look.pants);
    rect(c, x + 1, y - 9 + Math.max(0, -step), 4, 9 - Math.max(0, -step), look.pants);
    rect(c, x - 5, y - 1, 4, 1, '#212121'); rect(c, x + 1, y - 1, 4, 1, '#212121');
  }
  const top = y - (opts.seated ? 26 : 30);
  const bob = opts.seated ? 0 : Math.abs(Math.sin(opts.walk)) > .7 ? -1 : 0;
  // torso and arms
  rect(c, x - 7, top + 11 + bob, 14, 11, look.shirt);
  rect(c, x - 7, top + 11 + bob, 14, 2, 'rgba(255,255,255,.18)');
  const arm = opts.type ? (Math.sin(opts.type) > 0 ? 1 : 0) : 0;
  rect(c, x - 9, top + 12 + bob + arm, 2, 8, look.shirt); rect(c, x + 7, top + 12 + bob + (1 - arm) * (opts.type ? 1 : 0), 2, 8, look.shirt);
  rect(c, x - 9, top + 20 + bob + arm, 2, 2, look.skin); rect(c, x + 7, top + 20 + bob, 2, 2, look.skin);
  // head
  rect(c, x - 6, top + bob, 12, 11, look.skin);
  rect(c, x - 6, top - 1 + bob, 12, 4, look.hair);
  rect(c, x - 7, top + bob, 2, 6, look.hair); rect(c, x + 5, top + bob, 2, 6, look.hair);
  rect(c, x - 3, top + 5 + bob, 2, 2, '#1b1b1b'); rect(c, x + 2, top + 5 + bob, 2, 2, '#1b1b1b');
  rect(c, x - 1, top + 8 + bob, 3, 1, '#a1574a');
  if (look.hat) { rect(c, x - 7, top - 4 + bob, 14, 3, look.hat); rect(c, x - 5, top - 7 + bob, 10, 3, look.hat); }
  if (opts.selected) {
    c.strokeStyle = '#ffffff'; c.lineWidth = 1; c.setLineDash([3, 2]);
    c.strokeRect(x - 12.5, top - 9.5 + bob, 25, (opts.seated ? 34 : 41));
    c.setLineDash([]);
  }
  c.globalAlpha = 1;
}

function drawStatic(c: Ctx) {
  // floor
  for (let ty = 0; ty < H; ty += 24) for (let tx = 0; tx < W; tx += 24) rect(c, tx, ty, 24, 24, ((tx + ty) / 24) % 2 ? '#c3c7ce' : '#b5bac2');
  // corridor runner
  rect(c, 0, 290, W, 44, 'rgba(84,110,122,.18)');
  // back wall
  rect(c, 0, 0, W, 44, '#37474f'); rect(c, 0, 40, W, 4, '#263238'); rect(c, 0, 0, W, 2, '#546e7a');
  for (const x of [40, 230, 380, 548, 700, 880]) { rect(c, x, 8, 36, 24, '#eceff1'); rect(c, x + 2, 10, 32, 20, '#81d4fa'); rect(c, x + 17, 10, 2, 20, '#eceff1'); rect(c, x + 2, 19, 32, 2, '#eceff1'); }
  // rooms
  for (const room of rooms) {
    rect(c, room.x, room.y, room.w, room.h, room.id === 'lounge' ? 'rgba(255,143,177,.06)' : 'rgba(255,255,255,.03)');
    if (room.top) {
      rect(c, room.x - 3, room.y, 5, room.h - 34, room.color); rect(c, room.x + room.w - 2, room.y, 5, room.h - 34, room.color);
      rect(c, room.x - 3, room.y + room.h - 34, 5, 4, '#263238'); rect(c, room.x + room.w - 2, room.y + room.h - 34, 5, 4, '#263238');
    } else {
      const gap = room.x + room.w / 2 - 34;
      rect(c, room.x - 3, room.y, gap - room.x + 3, 6, room.color); rect(c, gap + 68, room.y, room.x + room.w + 3 - gap - 68, 6, room.color);
      rect(c, room.x - 3, room.y, 5, room.h, room.color); rect(c, room.x + room.w - 2, room.y, 5, room.h, room.color);
    }
  }
  // decor: histold (books), shotsnip (film), dnc (code)
  for (const [x, y] of [[262, 54], [892, 54]]) { // bookshelves
    box(c, x, y, 40, 44, '#6d4c41', '#4e342e', 4);
    for (let r = 0; r < 3; r++) for (let i = 0; i < 6; i++) rect(c, x + 3 + i * 6, y + 4 + r * 14, 4, 10, ['#e57373', '#64b5f6', '#81c784', '#ffd54f', '#ba68c8', '#4db6ac'][(i + r) % 6]);
  }
  for (const [x, y] of [[20, 268], [300, 268], [652, 268], [936, 268], [24, 580], [300, 580], [340, 580], [620, 580]]) plant(c, x, y);
  for (const d of spareDesks) { chair(c, seat(d), '#546e7a'); desk(c, d, screen.idle, 0, false); }
  // command room: whiteboard, meeting table
  rect(c, 352, 52, 64, 40, '#eceff1'); rect(c, 350, 50, 68, 2, '#90a4ae'); rect(c, 350, 92, 68, 3, '#90a4ae');
  for (const [dx, dy, w, col] of [[6, 8, 30, '#e53935'], [6, 16, 44, '#1e88e5'], [6, 24, 22, '#43a047']] as const) rect(c, 352 + dx, 52 + dy, w, 2, col);
  rect(c, 552, 50, 40, 46, '#90a4ae'); rect(c, 554, 52, 36, 42, '#cfd8dc'); for (let i = 0; i < 3; i++) rect(c, 568, 58 + i * 13, 8, 2, '#607d8b');
  for (let i = 0; i < 4; i++) { rect(c, 400 + i * 40, 202, 14, 10, '#455a64'); rect(c, 400 + i * 40, 248, 14, 10, '#455a64'); }
  box(c, 388, 212, 184, 30, '#8d6e63', '#5d4037', 8);
  rect(c, 410, 220, 18, 12, '#fffde7'); rect(c, 470, 218, 26, 14, '#29b6f6'); rect(c, 530, 222, 14, 10, '#fffde7');
  // lounge: rug, sofa, coffee table, ping-pong, dartboard
  rect(c, 372, 360, 216, 72, '#8e5a7a'); rect(c, 376, 364, 208, 64, '#a86b8f');
  box(c, 384, 362, 192, 18, '#455a64', '#37474f', 4); // sofa back
  box(c, 384, 382, 192, 14, '#546e7a', '#37474f', 6);
  rect(c, 380, 362, 8, 40, '#37474f'); rect(c, 572, 362, 8, 40, '#37474f');
  box(c, 446, 416, 68, 12, '#6d4c41', '#4e342e', 4);
  box(c, 412, 488, 136, 64, '#2e7d32', '#1b5e20', 8);
  rect(c, 412, 488, 136, 2, '#e8f5e9'); rect(c, 479, 488, 2, 64, '#e8f5e9'); rect(c, 412, 518, 136, 2, '#e8f5e9');
  rect(c, 478, 484, 4, 72, '#eceff1');
  c.fillStyle = '#c62828'; c.beginPath(); c.arc(612, 380, 12, 0, Math.PI * 2); c.fill();
  c.fillStyle = '#eceff1'; c.beginPath(); c.arc(612, 380, 8, 0, Math.PI * 2); c.fill();
  c.fillStyle = '#c62828'; c.beginPath(); c.arc(612, 380, 3, 0, Math.PI * 2); c.fill();
  // ops: server racks; kitchen: counter, coffee, fridge, vending, water cooler
  for (const x of [832, 872, 912]) { box(c, x, 354, 30, 72, '#37474f', '#263238', 4); for (let i = 0; i < 6; i++) rect(c, x + 3, 360 + i * 11, 24, 7, '#455a64'); }
  box(c, 660, 534, 130, 22, '#eceff1', '#b0bec5', 10);
  box(c, 672, 518, 22, 18, '#424242', '#212121', 2); rect(c, 680, 528, 6, 6, '#8d6e63');
  box(c, 730, 520, 34, 16, '#cfd8dc', '#90a4ae', 2); rect(c, 734, 523, 20, 10, '#263238');
  box(c, 840, 500, 34, 62, '#eceff1', '#b0bec5', 6); rect(c, 868, 512, 2, 14, '#90a4ae'); rect(c, 868, 534, 2, 18, '#90a4ae'); rect(c, 840, 530, 34, 1, '#b0bec5');
  box(c, 896, 494, 38, 70, '#c62828', '#8e0000', 6);
  rect(c, 900, 500, 22, 46, '#263238'); for (let r = 0; r < 5; r++) for (let i = 0; i < 3; i++) rect(c, 903 + i * 7, 503 + r * 9, 5, 6, ['#ffeb3b', '#4fc3f7', '#e57373', '#81c784'][(r + i) % 4]);
  rect(c, 925, 504, 6, 16, '#ffeb3b');
  box(c, 610, 296, 18, 22, '#90a4ae', '#607d8b', 4); rect(c, 612, 278, 14, 18, '#4fc3f7'); rect(c, 612, 278, 14, 3, '#e1f5fe');
  // labels
  c.textBaseline = 'middle'; c.textAlign = 'center';
  for (const room of rooms) {
    c.font = 'bold 13px "Cascadia Mono", Consolas, "Courier New", monospace';
    if (room.top) {
      c.fillStyle = '#102027'; c.fillText(room.label, room.x + room.w / 2 + 1, 23);
      c.fillStyle = room.color; c.fillText(room.label, room.x + room.w / 2, 22);
    } else {
      const w = c.measureText(room.label).width + 16;
      rect(c, room.x + 12, room.y + 14, w, 18, '#263238'); rect(c, room.x + 12, room.y + 14, 3, 18, room.color);
      c.textAlign = 'left'; c.fillStyle = room.color; c.fillText(room.label, room.x + 20, room.y + 23); c.textAlign = 'center';
    }
  }
}

function clock(c: Ctx) {
  const cx = 628, cy = 22;
  c.fillStyle = '#eceff1'; c.beginPath(); c.arc(cx, cy, 13, 0, Math.PI * 2); c.fill();
  c.strokeStyle = '#263238'; c.lineWidth = 2; c.stroke();
  const now = new Date(Date.now() + 330 * 60000); // IST
  const h = (now.getUTCHours() % 12 + now.getUTCMinutes() / 60) / 12 * Math.PI * 2, m = now.getUTCMinutes() / 60 * Math.PI * 2;
  c.lineWidth = 2; c.beginPath(); c.moveTo(cx, cy); c.lineTo(cx + Math.sin(h) * 6, cy - Math.cos(h) * 6); c.stroke();
  c.lineWidth = 1; c.beginPath(); c.moveTo(cx, cy); c.lineTo(cx + Math.sin(m) * 10, cy - Math.cos(m) * 10); c.stroke();
}

/* ---------- movement ---------- */

type Agent = { pos: Point; path: Point[]; seated: boolean; walk: number; restUntil: number; spot: number | null };

function roomOf(p: Point) { return rooms.find(r => p.x >= r.x && p.x <= r.x + r.w && p.y >= r.y && p.y <= r.y + r.h)?.id ?? 'corridor'; }

function route(from: Point, to: Point): Point[] {
  if (roomOf(from) === roomOf(to) && roomOf(to) !== 'corridor') return [to];
  const exitY = (p: Point) => roomOf(p) === 'corridor' ? p.y : CORRIDOR;
  const out: Point[] = [];
  if (roomOf(from) !== 'corridor') out.push({ x: from.x, y: exitY(from) });
  out.push({ x: to.x, y: exitY(to) });
  out.push(to);
  return out;
}

const reduced = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

/* ---------- component ---------- */

export function Office({ bots, selected, select }: { bots: OfficeBot[]; selected: string | null; select: (id: string) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const layer = useRef<HTMLDivElement>(null);
  const agents = useRef(new Map<string, Agent>());
  const live = useRef({ bots, selected });
  live.current = { bots, selected };

  // Send each bot to its desk when it has something on, or off to a break spot when it is idle.
  useEffect(() => {
    const still = reduced();
    const taken = new Set([...agents.current.values()].map(a => a.spot).filter((s): s is number => s !== null));
    bots.forEach((bot, index) => {
      const home = homes[bot.id] ?? spareDesks[index % spareDesks.length];
      let agent = agents.current.get(bot.id);
      if (!agent) {
        agent = { pos: bot.status === 'idle' ? { ...spots[index % spots.length] } : seat(home), path: [], seated: bot.status !== 'idle',
          walk: 0, restUntil: 0, spot: bot.status === 'idle' ? index % spots.length : null };
        if (agent.spot !== null) taken.add(agent.spot);
        agents.current.set(bot.id, agent);
        return;
      }
      const dest = agent.path.at(-1);
      const goingHome = dest && dest.x === seat(home).x && dest.y === seat(home).y;
      if (bot.status !== 'idle' && !agent.seated && !goingHome) {
        if (agent.spot !== null) taken.delete(agent.spot);
        agent.spot = null;
        agent.path = still ? [] : route(agent.pos, seat(home));
        if (still) { agent.pos = seat(home); agent.seated = true; }
      } else if (bot.status === 'idle' && agent.seated) {
        const free = spots.findIndex((_, i) => !taken.has(i));
        agent.spot = free < 0 ? 0 : free; taken.add(agent.spot);
        agent.seated = false;
        agent.path = still ? [] : route(agent.pos, spots[agent.spot]);
        if (still) agent.pos = { ...spots[agent.spot] };
      }
    });
  }, [bots]);

  useEffect(() => {
    const el = canvas.current!;
    const c = el.getContext('2d')!;
    const scale = Math.min(2, Math.max(1, Math.ceil(window.devicePixelRatio || 1)));
    el.width = W * scale; el.height = H * scale;
    const base = document.createElement('canvas');
    base.width = W * scale; base.height = H * scale;
    const b = base.getContext('2d')!;
    b.scale(scale, scale); b.imageSmoothingEnabled = false;
    drawStatic(b);
    let frame = 0, last = performance.now(), lastDraw = 0;
    const still = reduced();

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (now - lastDraw < 33) return; // about 30 fps is plenty for pixel art
      const dt = Math.min(.1, (now - last) / 1000); last = now; lastDraw = now;
      const t = now / 1000;
      const { bots: list, selected: sel } = live.current;

      list.forEach(bot => {
        const a = agents.current.get(bot.id);
        if (!a) return;
        const home = homes[bot.id];
        if (a.path.length) {
          const target = a.path[0];
          const dx = target.x - a.pos.x, dy = target.y - a.pos.y, dist = Math.hypot(dx, dy), speed = 70 * dt;
          a.walk += dt * 12;
          if (dist <= speed) {
            a.pos = { ...target }; a.path.shift();
            if (!a.path.length) {
              if (bot.status !== 'idle' && home && target.x === seat(home).x && target.y === seat(home).y) a.seated = true;
              a.restUntil = t + 8 + Math.random() * 14;
            }
          } else { a.pos = { x: a.pos.x + dx / dist * speed, y: a.pos.y + dy / dist * speed }; }
        } else if (bot.status === 'idle' && !a.seated && !still && t > a.restUntil && a.restUntil) {
          const used = new Set([...agents.current.values()].map(x => x.spot));
          const options = spots.map((_, i) => i).filter(i => !used.has(i));
          const others = [...agents.current.values()].filter(x => x !== a && !x.seated).map(x => x.path.at(-1) ?? x.pos);
          const roomy = options.filter(i => others.every(o => Math.hypot(o.x - spots[i].x, o.y - spots[i].y) > 90));
          const pool = roomy.length ? roomy : options;
          if (pool.length) { a.spot = pool[Math.floor(Math.random() * pool.length)]; a.path = route(a.pos, spots[a.spot]); }
          a.restUntil = 0;
        } else if (bot.status === 'idle' && !a.restUntil) { a.restUntil = t + 6 + Math.random() * 10; }
      });

      c.setTransform(1, 0, 0, 1, 0, 0);
      c.imageSmoothingEnabled = false;
      c.drawImage(base, 0, 0);
      c.setTransform(scale, 0, 0, scale, 0, 0);
      clock(c);
      // blinking rack lights and the whiteboard count
      for (const x of [832, 872, 912]) for (let i = 0; i < 6; i++) rect(c, x + 22, 362 + i * 11, 2, 2, (Math.floor(t * 2 + x + i * 3) % 4) ? '#69f0ae' : '#1b5e20');
      const pending = list.reduce((n, bot) => n + bot.decisions, 0);
      if (pending) { rect(c, 394, 70, 18, 14, '#ffb300'); c.fillStyle = '#1d1206'; c.font = 'bold 10px Consolas, monospace'; c.textAlign = 'center'; c.fillText(String(pending), 403, 78); }

      // painter's order: things lower on screen are drawn last
      type Item = { y: number; draw: () => void };
      const items: Item[] = [];
      list.forEach(bot => {
        const a = agents.current.get(bot.id);
        const home = homes[bot.id];
        const look = looks[bot.id] ?? fallbackLook;
        const isSel = sel === bot.id;
        if (home) items.push({ y: home.y + 1, draw: () => {
          chair(c, seat(home), bot.id === 'jarvis' ? '#4a148c' : '#37474f');
          if (a?.seated) person(c, a.pos, look, { seated: true, walk: 0, type: bot.status === 'working' && !still ? t * 14 : 0, selected: isSel, dim: false });
          desk(c, home, a?.seated ? screen[bot.status] : screen.idle, t, bot.status === 'working');
        } });
        if (a && !a.seated) items.push({ y: a.pos.y, draw: () => person(c, a.pos, look, { seated: false, walk: a.path.length ? a.walk : 0, type: 0, selected: isSel, dim: false }) });
      });
      items.sort((p, q) => p.y - q.y).forEach(item => item.draw());

      // move the HTML name tags and chips with their bots
      const host = layer.current;
      if (host) list.forEach(bot => {
        const a = agents.current.get(bot.id);
        const tag = host.querySelector<HTMLElement>(`[data-bot="${bot.id}"]`);
        const chip = host.querySelector<HTMLElement>(`[data-chip="${bot.id}"]`);
        if (!a || !tag) return;
        const headY = a.pos.y - (a.seated ? 30 : 34) - (bot.id === 'jarvis' ? 6 : 0);
        tag.style.left = (a.pos.x / W * 100) + '%'; tag.style.top = (headY / H * 100) + '%';
        if (chip) { chip.style.left = (a.pos.x / W * 100) + '%'; chip.style.top = ((a.seated && homes[bot.id] ? homes[bot.id].y + (homes[bot.id].boss ? 44 : 38) : a.pos.y + 4) / H * 100) + '%'; }
      });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, []);

  return <div className="office-stage">
    <canvas ref={canvas} className="office-canvas" role="img"
      aria-label={'Bot office: ' + bots.map(bot => bot.name + ', ' + statusLabel[bot.status].toLowerCase()).join('; ')} />
    <div className="office-layer" ref={layer}>
      {bots.map(bot => <button key={bot.id} data-bot={bot.id} className={'office-tag' + (selected === bot.id ? ' on' : '')}
        style={{ ['--tag' as string]: bot.channel ? channelColor[bot.channel] : '#c9a7ff' }}
        onClick={() => select(bot.id)} aria-label={bot.name + ': ' + statusLabel[bot.status]} aria-pressed={selected === bot.id}>
        {bot.status === 'working' && <span className="office-think" aria-hidden="true"><i /><i /><i /></span>}
        {bot.name.replace(/ (analyst|producer|monitor)$/i, '')}
      </button>)}
      {bots.filter(bot => bot.chip).map(bot => <span key={bot.id} data-chip={bot.id} className={'office-chip ' + bot.status} aria-hidden="true">
        {bot.chip.length > 34 ? bot.chip.slice(0, 33) + '…' : bot.chip}</span>)}
    </div>
  </div>;
}

/* ---------- page ---------- */

function Detail({ bot, time }: { bot: OfficeBot; time: Time }) {
  const look = looks[bot.id] ?? fallbackLook;
  const manage = bot.channel ?? 'histold';
  return <section className="panel office-detail" aria-live="polite">
    <div className="panel-head"><div className="office-who">
      <span className="office-face" style={{ background: look.shirt, borderColor: look.hair }} aria-hidden="true"><i style={{ background: look.skin }} /></span>
      <div><h2>{bot.name}</h2><p>{bot.role}{bot.channel ? ' · ' + channelName[bot.channel] : ''}</p></div></div>
      <span className={'status ' + statusTone[bot.status]}><span aria-hidden="true" />{statusLabel[bot.status]}</span></div>
    <div className="office-detail-body">
      {bot.task ? <div className="office-now">
        <small>{bot.task.status === 'running' ? 'Working on' : bot.task.status === 'queued' ? 'Next up' : 'Last assignment'} · {channelName[bot.task.channel]}</small>
        <p>{bot.task.instruction.slice(0, 280)}</p>
        <small>{bot.task.stage || bot.task.status} · {bot.task.engine} · since {time(bot.task.created)} IST</small>
        {bot.task.error && <p className="control-note">{bot.task.error}</p>}
        {bot.task.events.length > 0 && <ul className="office-events">{bot.task.events.slice(0, 4).map((event, i) =>
          <li key={i}><time>{time(event.at)}</time>{event.note}</li>)}</ul>}
      </div> : <p className="trace-muted">{bot.mission}</p>}
      {(bot.decisions > 0 || bot.problems > 0) && <p className="analytics-info">
        {bot.decisions > 0 && <>{bot.decisions} decision{bot.decisions > 1 ? 's' : ''} waiting for you. </>}
        {bot.problems > 0 && <>{bot.problems} open problem{bot.problems > 1 ? 's' : ''} found.</>}</p>}
      {bot.routines.length > 0 && <p className="trace-muted">Routines: {bot.routines.map(r => channelName[r.channel] + ' next ' + (r.next_at ? time(r.next_at) + ' IST' : 'soon')).join(' · ')}</p>}
      {bot.lastDone && <details><summary>Latest report · {time(bot.lastDone.updated)} IST</summary>
        <p className="assistant-reply">{bot.lastDone.report.slice(0, 1200)}</p></details>}
      <a className="action primary office-manage" href={'#/bots/' + manage}>Assign or manage in {channelName[manage]}</a>
    </div>
  </section>;
}

export function OfficePage({ data, time, busy, send }: { data: BotWorkspace; time: Time; busy: boolean; send?: Send }) {
  const bots = useMemo(() => officeBots(data), [data]);
  const [picked, setPicked] = useState<string | null>(null);
  const selected = picked && bots.some(bot => bot.id === picked) ? picked
    : (bots.find(bot => bot.status === 'working') ?? bots.find(bot => bot.status !== 'idle') ?? bots[0])?.id ?? null;
  const bot = bots.find(row => row.id === selected);
  const counts = (['working', 'approval', 'alert', 'error', 'queued', 'idle'] as const).map(s => [s, bots.filter(b => b.status === s).length] as const).filter(([, n]) => n);
  const feed = useMemo(() => (['histold', 'shotsnip', 'debugandchill'] as const).flatMap(channel => (data.channels[channel]?.tasks ?? [])
    .flatMap(task => task.events.map(event => ({ ...event, bot: task.bot, channel, id: task.id }))))
    .filter(row => row.at).sort((a, b) => (b.at ?? '').localeCompare(a.at ?? '')).slice(0, 14), [data]);
  const name = (id: string) => bots.find(row => row.id === id)?.name ?? id;
  const labs = (['debugandchill', 'shotsnip', 'histold'] as const).map(channel => data.channels[channel]?.growth)
    .filter((item): item is GrowthView => !!item);
  if (!bots.length) return <section className="panel empty">No bots yet. They appear after the dashboard restarts.</section>;
  return <div className="page-stack">
    <div className="office-summary" role="status">
      {counts.map(([s, n]) => <span key={s} className={'office-count ' + s}><i aria-hidden="true" />{n} {statusLabel[s].toLowerCase()}</span>)}
      <span className="insights-updated">Tap a name to see what that bot is doing.</span>
    </div>
    <div className="office-split">
      <section className="panel office-panel"><Office bots={bots} selected={selected} select={setPicked} /></section>
      <div className="page-stack">
        {bot && <Detail bot={bot} time={time} />}
        <section className="panel office-feed">
          <div className="panel-head"><div><h2>Office feed</h2><p>Latest steps from every bot, newest first.</p></div></div>
          {feed.length ? <ul>{feed.map((row, i) => <li key={row.id + i}>
            <time>{time(row.at)}</time>
            <span><b style={{ color: channelColor[row.channel] }}>{name(row.bot)}</b> <small>{channelName[row.channel]}</small><br />{row.note}</span>
          </li>)}</ul> : <p className="empty">Nothing yet.</p>}
        </section>
      </div>
    </div>
    {labs.length > 0 && <GrowthLabs labs={labs} time={time} busy={busy} send={send} />}
    <section className="office-roster" aria-label="Bots">
      {bots.map(row => <button key={row.id} className={'office-card' + (row.id === selected ? ' on' : '')} onClick={() => setPicked(row.id)}>
        <span className="office-face" style={{ background: (looks[row.id] ?? fallbackLook).shirt, borderColor: (looks[row.id] ?? fallbackLook).hair }} aria-hidden="true">
          <i style={{ background: (looks[row.id] ?? fallbackLook).skin }} /></span>
        <span><strong>{row.name}</strong><small>{row.chip || row.role}</small></span>
        <span className={'status ' + statusTone[row.status]}><span aria-hidden="true" />{statusLabel[row.status]}</span>
      </button>)}
    </section>
  </div>;
}
