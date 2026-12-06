import { useEffect, useMemo, useRef, useState } from 'react';
import type { BotChannel, BotWorkspace } from './Bots';
import type { Send } from './Controls';
import { GrowthLabs, type GrowthView } from './GrowthLab';

/**
 * The bot office: a small pixel-art social media agency. Each channel has a pod, Jarvis runs the strategy room,
 * Operations watches the NOC screens, and the content studio lights up ON AIR while a channel is uploading.
 * Bots with work sit at their desk (monitor = state); idle bots take a break in the café.
 * Drawn procedurally on one canvas; names and status chips are HTML on top so they stay sharp and clickable.
 */

type Time = (value: string | null) => string;
type ChannelId = 'histold' | 'shotsnip' | 'debugandchill';
type Task = BotChannel['tasks'][number];
type Status = 'uploading' | 'working' | 'producing' | 'approval' | 'alert' | 'error' | 'queued' | 'onduty' | 'idle';
type Point = { x: number; y: number };

const W = 960, H = 600, CORRIDOR = 314;
const channelName: Record<ChannelId, string> = { histold: 'Histold', shotsnip: 'Shotsnip', debugandchill: 'Debug and Chill' };
const channelColor: Record<ChannelId, string> = { histold: '#7fb0ff', shotsnip: '#ffcf35', debugandchill: '#4fd8c4' };
const statusLabel: Record<Status, string> = { uploading: 'Uploading', working: 'Working', producing: 'Making a post', approval: 'Needs your decision',
  alert: 'Problem found', error: 'Last run failed', queued: 'Queued', onduty: 'On duty', idle: 'On a break' };
const statusTone: Record<Status, string> = { uploading: 'good', working: 'good', producing: 'good', approval: 'warn', alert: 'warn', error: 'warn',
  queued: 'neutral', onduty: 'good', idle: 'neutral' };
const screenColor: Record<Status, string> = { uploading: '#ff5c8a', working: '#3ddc97', producing: '#7c8cff', approval: '#ffb300', alert: '#ff7043',
  error: '#ff5252', queued: '#4fc3f7', onduty: '#5aa9e6', idle: '#1c2230' };

type Room = { id: string; x: number; y: number; w: number; h: number; label: string; color: string; top: boolean; floor: 'oak' | 'studio' | 'cafe' | 'carpet' };
const rooms: Room[] = [
  { id: 'histold', x: 12, y: 58, w: 304, h: 232, label: 'HISTOLD', color: channelColor.histold, top: true, floor: 'oak' },
  { id: 'command', x: 328, y: 58, w: 304, h: 232, label: 'STRATEGY', color: '#c9a7ff', top: true, floor: 'carpet' },
  { id: 'shotsnip', x: 644, y: 58, w: 304, h: 232, label: 'SHOTSNIP', color: channelColor.shotsnip, top: true, floor: 'oak' },
  { id: 'debugandchill', x: 12, y: 340, w: 304, h: 256, label: 'DEBUG & CHILL', color: channelColor.debugandchill, top: false, floor: 'oak' },
  { id: 'studio', x: 328, y: 340, w: 304, h: 256, label: 'CONTENT STUDIO', color: '#ff5c8a', top: false, floor: 'studio' },
  { id: 'ops', x: 644, y: 340, w: 304, h: 256, label: 'OPS & CAFÉ', color: '#ff9f5a', top: false, floor: 'cafe' },
];

const roomShort: Record<string, string> = { histold: 'Histold', command: 'Strategy', shotsnip: 'Shotsnip', debugandchill: 'Debug & Chill',
  studio: 'Studio', ops: 'Ops & café' };

type Desk = { x: number; y: number; w: number; boss?: boolean; accent: string };
/** Each bot's own desk; the seat is where its feet go, just behind the desk top. */
const homes: Record<string, Desk> = {
  jarvis: { x: 432, y: 150, w: 96, boss: true, accent: '#c9a7ff' },
  histold: { x: 40, y: 128, w: 84, accent: channelColor.histold },
  shotsnip: { x: 672, y: 128, w: 84, accent: channelColor.shotsnip },
  debugandchill: { x: 40, y: 410, w: 84, accent: channelColor.debugandchill },
  operations: { x: 672, y: 404, w: 84, accent: '#ff9f5a' },
};
const spareDesks: Desk[] = [
  { x: 190, y: 128, w: 84, accent: channelColor.histold }, { x: 40, y: 216, w: 84, accent: channelColor.histold }, { x: 190, y: 216, w: 84, accent: channelColor.histold },
  { x: 822, y: 128, w: 84, accent: channelColor.shotsnip }, { x: 672, y: 216, w: 84, accent: channelColor.shotsnip }, { x: 822, y: 216, w: 84, accent: channelColor.shotsnip },
  { x: 190, y: 410, w: 84, accent: channelColor.debugandchill }, { x: 40, y: 500, w: 84, accent: channelColor.debugandchill }, { x: 190, y: 500, w: 84, accent: channelColor.debugandchill },
];
const seat = (desk: Desk): Point => ({ x: desk.x + (desk.boss ? 30 : 26), y: desk.y + 4 });
const STUDIO_SPOT: Point = { x: 512, y: 486 };

/** Café and corridor break spots, ordered so neighbours in the list are in different corners. */
const spots: Point[] = [
  { x: 706, y: 584 }, { x: 300, y: 320 }, { x: 852, y: 552 }, { x: 600, y: 324 }, { x: 760, y: 584 },
  { x: 902, y: 586 }, { x: 150, y: 320 }, { x: 930, y: 518 }, { x: 812, y: 588 }, { x: 420, y: 326 },
];

type Look = { skin: string; hair: string; hairStyle: 'short' | 'side' | 'curly' | 'bun' | 'buzz'; top: string; topStyle: 'blazer' | 'hoodie' | 'tee' | 'vest' | 'cardigan';
  inner: string; pants: string; shoes: string; hat?: 'cap' | 'beanie'; hatColor?: string; glasses?: boolean; headphones?: string; headset?: boolean };
const looks: Record<string, Look> = {
  jarvis: { skin: '#f1c9a0', hair: '#2b1d16', hairStyle: 'side', top: '#3b2f63', topStyle: 'blazer', inner: '#f5f1ff', pants: '#1f2230', shoes: '#111', glasses: true, headset: true },
  histold: { skin: '#d9a273', hair: '#1d1d22', hairStyle: 'curly', top: '#8a5a3c', topStyle: 'cardigan', inner: '#e9dfcf', pants: '#2e3a4f', shoes: '#3a2a1f', glasses: true },
  shotsnip: { skin: '#b7794a', hair: '#3a261a', hairStyle: 'short', top: '#f0b400', topStyle: 'hoodie', inner: '#fff3c4', pants: '#23262f', shoes: '#f2f2f2', hat: 'cap', hatColor: '#e53935' },
  debugandchill: { skin: '#f6d2b5', hair: '#ff7a45', hairStyle: 'bun', top: '#1aa595', topStyle: 'hoodie', inner: '#c8fff5', pants: '#202634', shoes: '#ff5c8a', headphones: '#ff5c8a' },
  operations: { skin: '#8a5a36', hair: '#101010', hairStyle: 'buzz', top: '#ef6c00', topStyle: 'vest', inner: '#2b3140', pants: '#3a4352', shoes: '#111', headset: true },
};
const fallbackLook: Look = { skin: '#f1c27d', hair: '#424242', hairStyle: 'short', top: '#78909c', topStyle: 'tee', inner: '#ddd', pants: '#37474f', shoes: '#111' };

export type OfficeBot = { id: string; name: string; role: string; mission: string; status: Status; channel: ChannelId | null;
  chip: string; task: (Task & { channel: ChannelId }) | null; lastDone: (Task & { channel: ChannelId }) | null;
  decisions: number; problems: number; routines: { channel: ChannelId; interval: number; next_at: string | null }[];
  /** Share of the bot's recent finished runs that completed, 0..1; null before it has run anything. */
  energy: number | null; recent: number };
/** Numbers for the wall screen in each channel room. */
export type OfficeStats = Partial<Record<ChannelId, { posts: number | null; views: number | null; viewsLabel: string }>>;
/** What each channel's pipeline is doing right now (from Studio HQ's live data). */
export type Activity = Partial<Record<ChannelId, { state: 'uploading' | 'making'; label: string; title?: string | null }>>;

const DAY = 86400000;

/** One entry per bot across all channels, with what it is doing right now. */
export function officeBots(data: BotWorkspace, activity: Activity = {}): OfficeBot[] {
  const map = new Map<string, OfficeBot>();
  const focus = new Map<string, ChannelId>(); // where a bot's waiting decision or problem lives
  for (const channel of ['histold', 'shotsnip', 'debugandchill'] as const) {
    const view = data.channels[channel];
    if (!view) continue;
    for (const bot of view.bots) if (!map.has(bot.id)) map.set(bot.id, { ...bot, status: 'idle', channel: null, chip: '', task: null,
      lastDone: null, decisions: 0, problems: 0, routines: [], energy: null, recent: 0 });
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
  // energy: how many of each bot's last 10 finished runs completed
  const finished = new Map<string, { status: string; updated: string }[]>();
  for (const channel of ['histold', 'shotsnip', 'debugandchill'] as const) for (const task of data.channels[channel]?.tasks ?? [])
    if (['completed', 'failed', 'interrupted'].includes(task.status)) {
      const rows = finished.get(task.bot) ?? []; rows.push({ status: task.status, updated: task.updated ?? '' }); finished.set(task.bot, rows);
    }
  for (const [id, rows] of finished) {
    const bot = map.get(id);
    if (!bot) continue;
    const last = rows.sort((a, b) => b.updated.localeCompare(a.updated)).slice(0, 10);
    bot.recent = last.length; bot.energy = last.filter(row => row.status === 'completed').length / last.length;
  }
  const order = ['jarvis', 'histold', 'shotsnip', 'debugandchill', 'operations'];
  return [...map.values()].map(bot => {
    const task = bot.task;
    const live = bot.id in channelColor ? activity[bot.id as ChannelId] : undefined;
    let status: Status = 'idle';
    if (live?.state === 'uploading') status = 'uploading';
    else if (task?.status === 'running') status = 'working';
    else if (live?.state === 'making') status = 'producing';
    else if (bot.decisions) status = 'approval';
    else if (bot.problems) status = 'alert';
    else if (task && ['failed', 'interrupted'].includes(task.status)) status = 'error';
    else if (task?.status === 'queued') status = 'queued';
    const own = bot.id in channelColor ? bot.id as ChannelId : null;
    const test = own ? data.channels[own]?.growth?.active : null;
    const next = bot.routines.map(r => r.next_at ? Date.parse(r.next_at) : NaN).filter(Number.isFinite).sort((a, b) => a - b)[0];
    if (status === 'idle' && (test || (next && next - Date.now() < 3 * 3600_000))) status = 'onduty';
    const channel = (['working', 'queued', 'error'].includes(status) ? task!.channel : null)
      ?? (live ? bot.id as ChannelId : null) ?? focus.get(bot.id) ?? task?.channel ?? (bot.id in channelColor ? bot.id as ChannelId : null);
    const chip = status === 'uploading' ? 'Uploading' + (live?.title ? ': ' + live.title : '') : status === 'producing' ? live!.label
      : status === 'working' ? (task!.stage || 'Working') : status === 'approval' ? bot.decisions + ' decision' + (bot.decisions > 1 ? 's' : '') + ' for you'
      : status === 'alert' ? bot.problems + ' open problem' + (bot.problems > 1 ? 's' : '') : status === 'error' ? 'Run ' + task!.status
      : status === 'queued' ? 'Waiting for a free slot'
      : status === 'onduty' ? (test ? 'Testing: ' + test.instruction : 'On duty · next check ' + (next && next > Date.now()
        ? 'in ' + Math.max(1, Math.round((next - Date.now()) / 60000)) + ' min' : 'now')) : '';
    return { ...bot, status, channel, chip };
  }).sort((a, b) => (order.indexOf(a.id) + 99) % 99 - (order.indexOf(b.id) + 99) % 99);
}

type Loose = Record<string, unknown>;
const obj = (value: unknown): Loose => (value && typeof value === 'object' ? value as Loose : {});

/** Which channel pipelines are uploading or making something, from the snapshot's live sections. */
export function officeActivity(snapshot: { histold_live?: unknown; shotsnip_workspace?: unknown; debugandchill?: unknown }): Activity {
  const out: Activity = {};
  const run = obj(obj(snapshot.histold_live).run);
  if (run.running) {
    const step = String(run.current ?? '');
    out.histold = { state: ['upload', 'publish'].includes(step) ? 'uploading' : 'making',
      label: String(run.current_label || 'Making a video'), title: (run.title as string) ?? null };
  }
  const shot = obj(obj(snapshot.shotsnip_workspace).live);
  const phase = String(shot.phase ?? '');
  if (['uploading', 'checking'].includes(phase)) out.shotsnip = { state: 'uploading', label: String(shot.label || 'Uploading') };
  else if (['scanning', 'capturing', 'analyzing', 'finishing'].includes(phase)) out.shotsnip = { state: 'making', label: String(shot.label || 'Making a Short') };
  const dnc = obj(obj(snapshot.debugandchill).live);
  const dphase = String(dnc.phase ?? 'idle');
  if (['posting', 'stories'].includes(dphase)) out.debugandchill = { state: 'uploading', label: String(dnc.label || 'Posting') };
  else if (dphase !== 'idle' && dnc.label) out.debugandchill = { state: 'making', label: String(dnc.label) };
  return out;
}

/** Posts in the last 24 h and the latest daily views per channel, from the snapshot. */
export function officeStats(snapshot: { activity?: unknown; analytics?: unknown; debugandchill?: unknown }): OfficeStats {
  const out: OfficeStats = {};
  const since = Date.now() - DAY;
  const rows = Array.isArray(snapshot.activity) ? snapshot.activity as Loose[] : [];
  const analytics = obj(snapshot.analytics);
  for (const channel of ['histold', 'shotsnip'] as const) {
    const posts = rows.filter(row => row.channel === channel && row.status === 'Published' && Date.parse(String(row.at ?? '')) > since).length;
    const series = (Array.isArray(analytics[channel]) ? analytics[channel] as Loose[] : []).find(item => item.id === 'youtube-daily');
    const points = Array.isArray(series?.points) ? series!.points as Loose[] : [];
    const latest = [...points].reverse().find(point => typeof point.value === 'number');
    out[channel] = { posts, views: latest ? latest.value as number : null, viewsLabel: 'views/day' };
  }
  const dnc = obj(snapshot.debugandchill);
  if (Object.keys(dnc).length) {
    const live = obj(dnc.live), accounts = obj(dnc.accounts);
    out.debugandchill = { posts: typeof live.posted_24h === 'number' ? live.posted_24h : null,
      views: typeof accounts.instagram_followers === 'number' ? accounts.instagram_followers : null, viewsLabel: 'followers' };
  }
  return out;
}

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });

/* ---------- drawing helpers ---------- */

type Ctx = CanvasRenderingContext2D;
const rect = (c: Ctx, x: number, y: number, w: number, h: number, color: string) => { c.fillStyle = color; c.fillRect(Math.round(x), Math.round(y), w, h); };
const shadow = (c: Ctx, x: number, y: number, w: number, h = 3) => rect(c, x, y, w, h, 'rgba(20,16,30,.18)');

function glow(c: Ctx, x: number, y: number, r: number, color: string, alpha = .35) {
  const g = c.createRadialGradient(x, y, 0, x, y, r);
  g.addColorStop(0, color); g.addColorStop(1, 'transparent');
  c.globalAlpha = alpha; c.fillStyle = g; c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2); c.fill(); c.globalAlpha = 1;
}

function neon(c: Ctx, text: string, x: number, y: number, color: string, size = 13, flicker = 1) {
  c.save();
  c.font = `bold ${size}px "Cascadia Mono", Consolas, monospace`; c.textAlign = 'center'; c.textBaseline = 'middle';
  c.shadowColor = color; c.shadowBlur = 10 * flicker; c.fillStyle = color; c.globalAlpha = .55 + .45 * flicker;
  c.fillText(text, x, y);
  c.shadowBlur = 0; c.globalAlpha = 1; c.fillStyle = '#ffffff'; c.globalAlpha = .55 * flicker; c.fillText(text, x, y);
  c.restore();
}

function heart(c: Ctx, x: number, y: number, color: string) {
  const px = [[1, 0], [3, 0], [0, 1], [1, 1], [2, 1], [3, 1], [4, 1], [0, 2], [1, 2], [2, 2], [3, 2], [4, 2], [1, 3], [2, 3], [3, 3], [2, 4]];
  c.fillStyle = color; for (const [a, b] of px) c.fillRect(Math.round(x) + a * 2, Math.round(y) + b * 2, 2, 2);
}

function plant(c: Ctx, x: number, y: number, t: number, big = false) {
  const s = big ? 1.4 : 1;
  rect(c, x - 7 * s, y - 9 * s, 14 * s, 11 * s, '#e7ded1'); rect(c, x - 7 * s, y - 9 * s, 14 * s, 2, '#fff');
  rect(c, x - 7 * s, y + 1 * s, 14 * s, 1, 'rgba(0,0,0,.15)');
  const sway = Math.sin(t * 1.3 + x) * 1.2;
  const leaves: [number, number, number, string][] = [[-9, -19, 8, '#2f9e5b'], [1, -27, 9, '#3cb371'], [6, -18, 8, '#2f9e5b'], [-4, -23, 7, '#57c98a'], [-2, -15, 6, '#278a4e']];
  for (const [dx, dy, size, col] of leaves) rect(c, x + dx * s + sway * (dy < -20 ? 1 : .5), y + dy * s, size * s, size * s * .8, col);
}

function floor(c: Ctx, room: Room) {
  const { x, y, w, h } = room;
  if (room.floor === 'oak') {
    for (let row = 0; row < h; row += 12) {
      const offset = (row / 12) % 2 ? 36 : 0;
      rect(c, x, y + row, w, 12, (row / 12) % 3 === 0 ? '#d6b48d' : (row / 12) % 3 === 1 ? '#dbbb95' : '#d1ae86');
      for (let px = x - offset; px < x + w; px += 72) rect(c, Math.max(x, px), y + row, 1, 12, 'rgba(120,80,40,.18)');
      rect(c, x, y + row + 11, w, 1, 'rgba(120,80,40,.15)');
    }
  } else if (room.floor === 'carpet') {
    rect(c, x, y, w, h, '#4b4470');
    for (let i = 0; i < w; i += 8) for (let j = 0; j < h; j += 8) if ((i + j) % 16 === 0) rect(c, x + i, y + j, 2, 2, 'rgba(255,255,255,.05)');
  } else if (room.floor === 'studio') {
    rect(c, x, y, w, h, '#2d2838');
    for (let i = 0; i < w; i += 24) rect(c, x + i, y, 1, h, 'rgba(255,255,255,.04)');
    for (let j = 0; j < h; j += 24) rect(c, x, y + j, w, 1, 'rgba(255,255,255,.04)');
  } else {
    for (let i = 0; i < w; i += 16) for (let j = 0; j < h; j += 16) rect(c, x + i, y + j, 16, 16, ((i + j) / 16) % 2 ? '#e9e2d6' : '#ddd4c5');
  }
}

function glassWall(c: Ctx, x: number, y: number, w: number, h: number, color: string) {
  rect(c, x, y, w, h, 'rgba(190,225,255,.35)');
  if (w > h) { rect(c, x, y, w, 1, 'rgba(255,255,255,.8)'); rect(c, x, y + h - 2, w, 2, color); }
  else { rect(c, x, y, 1, h, 'rgba(255,255,255,.8)'); rect(c, x + w - 2, y, 2, h, color); }
}

function deskShape(c: Ctx, d: Desk) {
  const h = d.boss ? 28 : 22;
  shadow(c, d.x + 3, d.y + h + 10, d.w - 4, 4);
  rect(c, d.x + 4, d.y + h, 3, 12, '#2b2b33'); rect(c, d.x + d.w - 7, d.y + h, 3, 12, '#2b2b33');
  rect(c, d.x, d.y, d.w, h, d.boss ? '#3a3448' : '#f3efe7');
  rect(c, d.x, d.y, d.w, 1, 'rgba(255,255,255,.7)');
  rect(c, d.x, d.y + h - 3, d.w, 3, d.boss ? '#2a2535' : '#d9d2c4');
  rect(c, d.x, d.y + h - 3, d.w, 1, d.accent);
}

function monitor(c: Ctx, d: Desk, status: Status, t: number) {
  const mx = d.x + d.w - 34, my = d.y - 16, on = status !== 'idle';
  rect(c, mx + 12, my + 20, 6, 5, '#1b1b22'); rect(c, mx + 8, my + 24, 14, 2, '#1b1b22');
  rect(c, mx - 1, my - 1, 32, 22, '#0f1117');
  rect(c, mx + 1, my + 1, 28, 18, on ? '#0d1420' : screenColor.idle);
  if (status === 'uploading') {
    rect(c, mx + 4, my + 7, 22, 4, '#2a2f3d'); rect(c, mx + 4, my + 7, Math.round(22 * ((t * .25) % 1)), 4, screenColor.uploading);
    rect(c, mx + 12, my + 13, 6, 3, '#fff');
  } else if (status === 'onduty') {
    for (let i = 0; i < 5; i++) rect(c, mx + 4 + i * 5, my + 15 - Math.round(4 + 3 * Math.sin(t * .6 + i)), 3, Math.round(4 + 3 * Math.sin(t * .6 + i)), i % 2 ? '#5aa9e6' : '#3ddc97');
    rect(c, mx + 4, my + 3, 16, 2, 'rgba(255,255,255,.45)');
  } else if (status === 'working' || status === 'producing') {
    const col = screenColor[status];
    for (let i = 0; i < 4; i++) rect(c, mx + 4, my + 3 + i * 4, 4 + ((Math.floor(t * 3) + i * 7) % 18), 2, i % 2 ? col : 'rgba(255,255,255,.55)');
  } else if (on) {
    rect(c, mx + 1, my + 1, 28, 18, screenColor[status]);
    rect(c, mx + 13, my + 4, 3, 7, '#1d1206'); rect(c, mx + 13, my + 13, 3, 3, '#1d1206');
  } else {
    rect(c, mx + 3, my + 3, 8, 2, 'rgba(255,255,255,.06)');
  }
  if (on) glow(c, mx + 15, my + 10, 26, screenColor[status], .18);
}

function deskProps(c: Ctx, d: Desk, t: number, active: boolean) {
  rect(c, d.x + 10, d.y + 8, 28, 6, '#2b2f3a'); rect(c, d.x + 11, d.y + 9, 26, 1, '#4a5060'); // keyboard
  rect(c, d.x + 42, d.y + 9, 6, 8, '#2b2f3a'); // mouse pad
  rect(c, d.x + 4, d.y + 3, 5, 6, d.accent); rect(c, d.x + 4, d.y + 3, 5, 1, '#fff'); // mug
  if (active) for (let i = 0; i < 2; i++) { const k = (t * .8 + i * .5) % 1; c.globalAlpha = .5 * (1 - k); rect(c, d.x + 5 + i * 2, d.y - 2 - k * 8, 1, 3, '#fff'); c.globalAlpha = 1; }
}

function chair(c: Ctx, p: Point, accent: string) {
  rect(c, p.x - 11, p.y - 32, 22, 18, '#1f2230'); rect(c, p.x - 11, p.y - 32, 22, 2, accent);
  rect(c, p.x - 9, p.y - 29, 18, 12, '#2a2e3d');
}

/** The live stats screen on a channel room wall. */
function statScreen(c: Ctx, x: number, y: number, color: string, stat: { posts: number | null; views: number | null; viewsLabel: string } | undefined, t: number) {
  rect(c, x - 2, y - 2, 96, 32, '#0f1117'); rect(c, x, y, 92, 28, '#101826');
  rect(c, x, y, 92, 1, color);
  c.save(); c.font = 'bold 8px "Cascadia Mono", Consolas, monospace'; c.textBaseline = 'middle'; c.textAlign = 'left';
  const val = (n: number | null) => n === null ? '--' : compact.format(n);
  c.fillStyle = color; c.fillText(val(stat?.posts ?? null), x + 5, y + 9);
  c.fillStyle = '#9aa6bf'; c.fillText('posts 24h', x + 38, y + 9);
  c.fillStyle = '#fff'; c.fillText(val(stat?.views ?? null), x + 5, y + 20);
  c.fillStyle = '#9aa6bf'; c.fillText(stat?.viewsLabel ?? 'views', x + 38, y + 20);
  c.restore();
  if (Math.floor(t * 1.2) % 2) rect(c, x + 87, y + 3, 2, 2, '#ff3b3b'); // live dot
}

/** A tiny battery on a bot's desk: green when its recent runs finish, amber or red when they keep failing. */
function battery(c: Ctx, x: number, y: number, energy: number | null) {
  rect(c, x - 1, y - 1, 14, 7, OUTLINE); rect(c, x + 13, y + 1, 2, 3, OUTLINE); rect(c, x, y, 12, 5, '#2a2f3d');
  if (energy === null) return;
  const bars = Math.max(1, Math.round(energy * 4));
  const col = energy >= .75 ? '#3ddc97' : energy >= .4 ? '#ffb300' : '#ff5252';
  for (let i = 0; i < bars; i++) rect(c, x + 1 + i * 3, y + 1, 2, 3, col);
}

/* ---------- characters ---------- */

const OUTLINE = '#1a1622';

function part(c: Ctx, x: number, y: number, w: number, h: number, color: string) {
  rect(c, x - 1, y - 1, w + 2, h + 2, OUTLINE); rect(c, x, y, w, h, color);
}

function shade(hex: string, amount: number) {
  const n = parseInt(hex.replace('#', '').padEnd(6, '0').slice(0, 6), 16);
  const f = (v: number) => Math.max(0, Math.min(255, Math.round(v + amount)));
  return `rgb(${f(n >> 16)},${f((n >> 8) & 255)},${f(n & 255)})`;
}

type Pose = { seated: boolean; walk: number; type: number; blink: boolean; bob: number; selected: boolean; phone: boolean; cheer: boolean };

function person(c: Ctx, p: Point, look: Look, pose: Pose) {
  const x = Math.round(p.x), y = Math.round(p.y);
  if (!pose.seated) {
    c.fillStyle = 'rgba(20,16,30,.25)'; c.beginPath(); c.ellipse(x, y + 1, 10, 3, 0, 0, Math.PI * 2); c.fill();
    const step = Math.sin(pose.walk) * 2.5;
    const lift = (v: number) => Math.max(0, v);
    part(c, x - 6, y - 11 + lift(step), 5, 10 - lift(step), look.pants);
    part(c, x + 1, y - 11 + lift(-step), 5, 10 - lift(-step), look.pants);
    rect(c, x - 7, y - 2, 6, 2, look.shoes); rect(c, x + 1, y - 2, 6, 2, look.shoes);
  }
  const top = y - (pose.seated ? 32 : 37) + pose.bob;
  // arms behind the torso outline
  const swing = pose.seated ? (pose.type ? (Math.sin(pose.type) > 0 ? 1 : 0) : 0) : Math.round(Math.sin(pose.walk) * 2);
  const armY = top + 15;
  part(c, x - 11, armY + swing, 3, 10, look.top); part(c, x + 8, armY - swing, 3, 10, look.top);
  rect(c, x - 11, armY + 10 + swing, 3, 2, look.skin);
  if (pose.cheer) { part(c, x + 8, armY - 9, 3, 9, look.top); rect(c, x + 8, armY - 11, 3, 2, look.skin); }
  else rect(c, x + 8, armY + 10 - swing, 3, 2, look.skin);
  // torso
  part(c, x - 8, top + 13, 16, 13, look.top);
  rect(c, x + 4, top + 14, 4, 12, shade(look.top, -22));
  rect(c, x - 8, top + 13, 16, 1, shade(look.top, 30));
  if (look.topStyle === 'blazer') { rect(c, x - 2, top + 13, 4, 8, look.inner); rect(c, x - 1, top + 15, 2, 5, '#c9a7ff'); }
  if (look.topStyle === 'cardigan') { rect(c, x - 2, top + 13, 4, 13, look.inner); rect(c, x - 3, top + 17, 1, 1, '#fff'); rect(c, x - 3, top + 21, 1, 1, '#fff'); }
  if (look.topStyle === 'hoodie') { rect(c, x - 6, top + 13, 12, 2, shade(look.top, -30)); rect(c, x - 2, top + 15, 1, 4, look.inner); rect(c, x + 1, top + 15, 1, 4, look.inner);
    rect(c, x - 5, top + 21, 10, 4, shade(look.top, -12)); }
  if (look.topStyle === 'vest') { rect(c, x - 8, top + 18, 16, 2, '#f4f46a'); rect(c, x - 8, top + 22, 16, 2, '#f4f46a'); rect(c, x - 1, top + 13, 2, 13, look.inner); }
  if (look.topStyle === 'tee') rect(c, x - 3, top + 13, 6, 2, look.inner);
  // phone in hand on a break
  if (pose.phone) { rect(c, x - 13, armY + 7, 4, 6, '#14161d'); rect(c, x - 12, armY + 8, 2, 4, '#7fd0ff'); }
  // neck and head
  rect(c, x - 2, top + 11, 4, 3, shade(look.skin, -18));
  part(c, x - 7, top, 14, 12, look.skin);
  rect(c, x + 4, top + 1, 3, 11, shade(look.skin, -14));
  rect(c, x - 5, top + 8, 2, 1, 'rgba(255,120,120,.45)');
  rect(c, x + 3, top + 8, 2, 1, 'rgba(255,120,120,.45)');
  // eyes
  if (pose.blink) { rect(c, x - 4, top + 6, 3, 1, OUTLINE); rect(c, x + 1, top + 6, 3, 1, OUTLINE); }
  else { rect(c, x - 4, top + 5, 2, 3, OUTLINE); rect(c, x + 2, top + 5, 2, 3, OUTLINE); rect(c, x - 4, top + 5, 1, 1, '#fff'); rect(c, x + 2, top + 5, 1, 1, '#fff'); }
  rect(c, x - 1, top + 9, 3, 1, pose.cheer ? OUTLINE : '#9c4a3c');
  if (pose.cheer) rect(c, x - 1, top + 10, 3, 1, '#d36');
  if (look.glasses) { rect(c, x - 5, top + 4, 4, 1, OUTLINE); rect(c, x + 1, top + 4, 4, 1, OUTLINE); rect(c, x - 1, top + 5, 2, 1, OUTLINE);
    rect(c, x - 5, top + 4, 1, 4, OUTLINE); rect(c, x + 4, top + 4, 1, 4, OUTLINE); }
  // hair
  const hair = look.hair, dark = shade(look.hair, -25);
  if (look.hairStyle === 'side') { rect(c, x - 8, top - 2, 16, 5, hair); rect(c, x - 8, top + 3, 3, 4, hair); rect(c, x + 2, top - 3, 6, 2, hair); rect(c, x - 2, top + 1, 6, 1, dark); }
  if (look.hairStyle === 'curly') { for (let i = 0; i < 8; i++) rect(c, x - 8 + i * 2, top - 3 + (i % 2), 3, 4, i % 2 ? hair : dark); rect(c, x - 8, top + 1, 3, 6, hair); rect(c, x + 5, top + 1, 3, 6, hair); }
  if (look.hairStyle === 'short') { rect(c, x - 8, top - 2, 16, 4, hair); rect(c, x - 8, top + 2, 2, 3, hair); rect(c, x + 6, top + 2, 2, 3, hair); }
  if (look.hairStyle === 'bun') { rect(c, x - 8, top - 2, 16, 5, hair); rect(c, x - 3, top - 7, 6, 5, hair); rect(c, x - 2, top - 6, 2, 1, shade(hair, 30));
    rect(c, x - 8, top + 3, 3, 8, hair); rect(c, x + 5, top + 3, 3, 8, hair); }
  if (look.hairStyle === 'buzz') { rect(c, x - 7, top - 1, 14, 3, hair); rect(c, x - 7, top + 2, 1, 3, hair); rect(c, x + 6, top + 2, 1, 3, hair); }
  if (look.hat === 'cap') { rect(c, x - 8, top - 3, 16, 5, look.hatColor ?? '#e53935'); rect(c, x - 8, top + 1, 20, 2, shade(look.hatColor ?? '#e53935', -30)); rect(c, x - 1, top - 3, 2, 1, '#fff'); }
  if (look.headphones) { rect(c, x - 9, top - 4, 18, 2, OUTLINE); rect(c, x - 10, top + 3, 4, 6, look.headphones); rect(c, x + 6, top + 3, 4, 6, look.headphones); }
  if (look.headset) { rect(c, x - 9, top + 2, 2, 6, OUTLINE); rect(c, x - 8, top + 8, 5, 1, OUTLINE); rect(c, x - 4, top + 8, 2, 2, '#ff5c8a'); }
  if (pose.selected) {
    c.strokeStyle = '#ffffff'; c.lineWidth = 1; c.setLineDash([3, 2]);
    c.strokeRect(x - 13.5, top - 9.5, 27, pose.seated ? 40 : 48);
    c.setLineDash([]);
  }
}

/* ---------- the room ---------- */

function skyColors(hourIst: number): [string, string, boolean] {
  if (hourIst >= 7 && hourIst < 17) return ['#7cc7ff', '#cfe9ff', false];
  if (hourIst >= 17 && hourIst < 19.5) return ['#ff9a6b', '#ffd59e', false];
  if (hourIst >= 5 && hourIst < 7) return ['#8fa7ff', '#ffc8a8', false];
  return ['#141b3a', '#2a2f5c', true];
}

function wall(c: Ctx, t: number) {
  rect(c, 0, 0, W, 56, '#262a35');
  for (let row = 0; row < 56; row += 7) for (let col = (row / 7) % 2 ? 0 : 12; col < W; col += 24) rect(c, col, row, 22, 6, 'rgba(255,255,255,.025)');
  rect(c, 0, 52, W, 4, '#171a22');
  const now = new Date(Date.now() + 330 * 60000);
  const hour = now.getUTCHours() + now.getUTCMinutes() / 60;
  const [top, bottom, night] = skyColors(hour);
  for (const x of [28, 214, 698, 884]) {
    rect(c, x - 2, 6, 52, 38, '#11151c');
    const g = c.createLinearGradient(0, 8, 0, 42); g.addColorStop(0, top); g.addColorStop(1, bottom);
    c.fillStyle = g; c.fillRect(x, 8, 48, 34);
    const heights = [14, 22, 10, 26, 18, 12];
    heights.forEach((h, i) => {
      rect(c, x + i * 8, 42 - h, 7, h, night ? '#0b0f24' : '#5b6b8c');
      if (night) for (let k = 0; k < h - 4; k += 4) if ((i * 7 + k + Math.floor(t / 4)) % 5 === 0) rect(c, x + i * 8 + 2, 42 - h + 2 + k, 2, 2, '#ffd86b');
    });
    if (!night) rect(c, x + 34, 12, 6, 6, '#fff6b0');
    rect(c, x + 23, 8, 2, 34, '#11151c');
  }
  neon(c, '★ CREATE · POST · GROW ★', 480, 18, '#ff5c8a', 12, .85 + .15 * Math.sin(t * 6) * (Math.sin(t * .7) > .95 ? 1 : 0));
  for (const room of rooms.filter(r => r.top)) neon(c, room.label, room.x + room.w / 2, 40, room.color, 11, 1);
}

function clock(c: Ctx) {
  const cx = 640, cy = 22;
  c.fillStyle = '#f5f1e8'; c.beginPath(); c.arc(cx, cy, 12, 0, Math.PI * 2); c.fill();
  c.strokeStyle = '#11151c'; c.lineWidth = 2; c.stroke();
  const now = new Date(Date.now() + 330 * 60000);
  const h = (now.getUTCHours() % 12 + now.getUTCMinutes() / 60) / 12 * Math.PI * 2, m = now.getUTCMinutes() / 60 * Math.PI * 2;
  c.lineWidth = 2; c.beginPath(); c.moveTo(cx, cy); c.lineTo(cx + Math.sin(h) * 5, cy - Math.cos(h) * 5); c.stroke();
  c.lineWidth = 1; c.beginPath(); c.moveTo(cx, cy); c.lineTo(cx + Math.sin(m) * 9, cy - Math.cos(m) * 9); c.stroke();
}

function drawStatic(c: Ctx) {
  rect(c, 0, 0, W, H, '#a9b0ba');
  // corridor: polished concrete with a runner
  for (let i = 0; i < W; i += 48) rect(c, i, 290, 47, 50, i % 96 ? '#b7bec7' : '#b1b8c2');
  rect(c, 0, 306, W, 18, '#3f4658'); rect(c, 0, 306, W, 1, '#596178'); rect(c, 0, 323, W, 1, '#2c3242');
  for (let i = 8; i < W; i += 32) rect(c, i, 314, 14, 2, '#ffcf35');
  for (const room of rooms) floor(c, room);
  // pod rugs
  for (const [x, y, col] of [[30, 110, '#7fb0ff'], [662, 110, '#ffcf35'], [30, 392, '#4fd8c4']] as const) {
    c.globalAlpha = .16; rect(c, x, y, 264, 160, col); c.globalAlpha = 1;
  }
  // glass partitions
  for (const room of rooms) {
    if (room.top) {
      glassWall(c, room.x - 4, room.y, 5, room.h - 40, room.color); glassWall(c, room.x + room.w - 1, room.y, 5, room.h - 40, room.color);
    } else {
      const gap = room.x + room.w / 2 - 36;
      glassWall(c, room.x - 4, room.y, gap - room.x + 4, 5, room.color); glassWall(c, gap + 72, room.y, room.x + room.w + 4 - gap - 72, 5, room.color);
      glassWall(c, room.x - 4, room.y, 5, room.h, room.color); glassWall(c, room.x + room.w - 1, room.y, 5, room.h, room.color);
      // floor sign
      c.font = 'bold 11px "Cascadia Mono", Consolas, monospace'; c.textBaseline = 'middle';
      const w = c.measureText(room.label).width + 18;
      rect(c, room.x + 12, room.y + 14, w, 18, '#1b1f2a'); rect(c, room.x + 12, room.y + 14, 3, 18, room.color);
      c.textAlign = 'left'; c.fillStyle = room.color; c.fillText(room.label, room.x + 21, room.y + 23);
    }
  }
  // channel posters on the pod walls
  const poster = (x: number, y: number, bg: string, fg: string, kind: 'play' | 'book' | 'code') => {
    rect(c, x - 1, y - 1, 30, 22, '#11151c'); rect(c, x, y, 28, 20, bg);
    if (kind === 'play') { rect(c, x + 9, y + 5, 10, 10, fg); rect(c, x + 12, y + 7, 2, 6, bg); rect(c, x + 14, y + 8, 2, 4, bg); }
    if (kind === 'book') { rect(c, x + 6, y + 5, 7, 10, fg); rect(c, x + 15, y + 5, 7, 10, fg); rect(c, x + 13, y + 5, 2, 10, bg); }
    if (kind === 'code') { rect(c, x + 5, y + 9, 3, 2, fg); rect(c, x + 8, y + 7, 2, 2, fg); rect(c, x + 8, y + 11, 2, 2, fg); rect(c, x + 18, y + 7, 2, 2, fg); rect(c, x + 18, y + 11, 2, 2, fg); rect(c, x + 20, y + 9, 3, 2, fg); }
  };
  poster(250, 66, '#1d2d4d', '#7fb0ff', 'book'); poster(882, 66, '#3a2f0a', '#ffcf35', 'play'); poster(250, 352, '#0f3530', '#4fd8c4', 'code');
  // spare pod desks
  for (const d of spareDesks) { chair(c, seat(d), d.accent); deskShape(c, d); monitor(c, d, 'idle', 0); deskProps(c, d, 0, false); }
  // strategy room: sticky-note wall, glass meeting table
  rect(c, 340, 66, 40, 60, '#f5f1e8'); rect(c, 340, 66, 40, 2, '#c9a7ff');
  const notes = ['#ffd54f', '#ff8fb1', '#7fd0ff', '#a5e887'];
  for (let i = 0; i < 12; i++) rect(c, 343 + (i % 3) * 12, 71 + Math.floor(i / 3) * 13, 9, 9, notes[(i * 7) % 4]);
  for (let i = 0; i < 4; i++) { rect(c, 404 + i * 42, 214, 16, 10, '#1f2230'); rect(c, 404 + i * 42, 262, 16, 10, '#1f2230'); }
  shadow(c, 392, 252, 180, 5);
  rect(c, 388, 224, 184, 30, 'rgba(200,235,255,.55)'); rect(c, 388, 224, 184, 1, '#fff'); rect(c, 388, 253, 184, 2, 'rgba(120,160,200,.6)');
  rect(c, 412, 232, 20, 12, '#fffdf5'); rect(c, 468, 230, 28, 16, '#1b1f2a'); rect(c, 470, 232, 24, 12, '#7c8cff'); rect(c, 528, 233, 16, 11, '#fffdf5');
  // ops: racks
  for (const x of [880, 914]) { shadow(c, x + 2, 432, 28); rect(c, x, 352, 28, 78, '#1c2029'); for (let i = 0; i < 7; i++) rect(c, x + 3, 357 + i * 10, 22, 7, '#2b313e'); }
  // café: coffee bar, fridge, beanbags, arcade
  shadow(c, 664, 556, 130, 5);
  rect(c, 660, 528, 136, 26, '#5a3d2b'); rect(c, 660, 528, 136, 4, '#8a6247'); rect(c, 660, 528, 136, 1, '#c79a76');
  rect(c, 672, 512, 22, 18, '#c0c6cf'); rect(c, 674, 514, 18, 6, '#8a929e'); rect(c, 680, 522, 6, 6, '#3a2a1f');
  for (let i = 0; i < 3; i++) rect(c, 708 + i * 10, 520, 7, 9, ['#ff5c8a', '#4fd8c4', '#ffcf35'][i]);
  rect(c, 752, 516, 30, 12, '#2b2f3a'); rect(c, 754, 518, 26, 8, '#ff9f5a');
  for (const [x, y, col] of [[840, 536, '#ff5c8a'], [890, 570, '#7c8cff'], [800, 574, '#ffcf35']] as const) {
    shadow(c, x - 12, y + 9, 26, 4);
    c.fillStyle = col; c.beginPath(); c.ellipse(x, y, 14, 9, 0, 0, Math.PI * 2); c.fill();
    c.fillStyle = 'rgba(255,255,255,.25)'; c.beginPath(); c.ellipse(x - 4, y - 3, 6, 3, 0, 0, Math.PI * 2); c.fill();
  }
  rect(c, 918, 470, 26, 40, '#3b2f63'); rect(c, 921, 474, 20, 14, '#11151c'); rect(c, 922, 492, 18, 6, '#2a2240'); rect(c, 925, 494, 3, 3, '#ff5c8a'); rect(c, 933, 494, 3, 3, '#4fd8c4');
  // content studio: backdrop, softboxes, stool, edit bay
  const bd = c.createLinearGradient(452, 352, 572, 420); bd.addColorStop(0, '#ff5c8a'); bd.addColorStop(1, '#7c4dff');
  c.fillStyle = bd; c.fillRect(452, 352, 120, 76);
  rect(c, 452, 428, 120, 12, 'rgba(255,255,255,.12)');
  heart(c, 462, 362, 'rgba(255,255,255,.35)'); heart(c, 552, 400, 'rgba(255,255,255,.25)');
  for (const x of [404, 606]) { rect(c, x + 6, 420, 2, 60, '#3a3446'); rect(c, x - 2, 404, 18, 18, '#f5f1e8'); rect(c, x, 406, 14, 14, '#fffdf5'); rect(c, x + 2, 480, 10, 2, '#3a3446'); }
  rect(c, 504, 488, 16, 4, '#3a3446'); rect(c, 510, 492, 4, 12, '#3a3446'); // stool
  rect(c, 510, 528, 4, 34, '#2b2633'); rect(c, 502, 560, 20, 2, '#2b2633'); rect(c, 504, 516, 16, 12, '#14161d'); rect(c, 508, 519, 8, 6, '#3a3f4f'); // camera
  rect(c, 540, 540, 70, 22, '#3a3448'); rect(c, 540, 540, 70, 1, '#5a5468'); rect(c, 548, 524, 40, 16, '#0f1117'); // edit bay
  for (let i = 0; i < 16; i++) rect(c, 551 + i * 2, 532 - (i * 5) % 7, 1, 2 + (i * 5) % 7, '#ff5c8a');
  rect(c, 340, 520, 46, 36, '#2a2433'); rect(c, 344, 524, 38, 28, '#3a3446'); // studio couch
}

type Particle = { x: number; y: number; born: number; kind: 'heart' | 'like' | 'play' | 'spark'; drift: number; color?: string };

/** How dark the office gets, from the IST hour: lights on in the evening, full night after 19:30, sunrise from 05:00. */
function darkness(hourIst: number) {
  if (hourIst >= 7 && hourIst < 17) return 0;
  if (hourIst >= 17 && hourIst < 19.5) return (hourIst - 17) / 2.5 * .42;
  if (hourIst >= 5 && hourIst < 7) return (7 - hourIst) / 2 * .42;
  return .42;
}

type Emote = 'ask' | 'alert' | 'done' | 'go' | 'doc';
/** A small pixel speech bubble beside a bot's head. */
function bubble(c: Ctx, x: number, y: number, kind: Emote, t: number, pop: number) {
  const s = Math.min(1, pop * 4); // quick pop-in
  if (s <= 0) return;
  const bx = Math.round(x), by = Math.round(y + Math.sin(t * 3) * 1.2 + (1 - s) * 4);
  c.globalAlpha = s;
  rect(c, bx - 1, by - 1, 16, 14, OUTLINE); rect(c, bx, by, 14, 12, '#fffdf5');
  rect(c, bx + 1, by + 12, 4, 2, OUTLINE); rect(c, bx + 2, by + 12, 2, 1, '#fffdf5'); // tail
  if (kind === 'alert') { rect(c, bx + 6, by + 2, 2, 5, '#ff5252'); rect(c, bx + 6, by + 8, 2, 2, '#ff5252'); }
  if (kind === 'ask') { rect(c, bx + 5, by + 2, 4, 1, '#e09400'); rect(c, bx + 8, by + 3, 1, 2, '#e09400'); rect(c, bx + 6, by + 5, 2, 2, '#e09400'); rect(c, bx + 6, by + 8, 2, 2, '#e09400'); }
  if (kind === 'done') { rect(c, bx + 3, by + 6, 2, 2, '#22a86a'); rect(c, bx + 5, by + 7, 2, 2, '#22a86a'); rect(c, bx + 7, by + 5, 2, 2, '#22a86a'); rect(c, bx + 9, by + 3, 2, 2, '#22a86a'); }
  if (kind === 'doc') { rect(c, bx + 4, by + 2, 7, 8, '#7fb0ff'); rect(c, bx + 5, by + 3, 5, 6, '#fff'); rect(c, bx + 6, by + 4, 3, 1, '#7c8cff'); rect(c, bx + 6, by + 6, 3, 1, '#7c8cff'); }
  if (kind === 'go') { rect(c, bx + 6, by + 2, 2, 8, '#7c8cff'); rect(c, bx + 3, by + 5, 8, 2, '#7c8cff'); rect(c, bx + 4, by + 3, 2, 2, '#b3bcff'); rect(c, bx + 8, by + 7, 2, 2, '#b3bcff'); }
  c.globalAlpha = 1;
}

/* ---------- movement ---------- */

type Agent = { pos: Point; path: Point[]; seated: boolean; walk: number; restUntil: number; spot: number | null; phone: boolean; blinkAt: number;
  status: Status; doneId: string | null; emote: { kind: Emote; at: number; until: number } | null; burst: number;
  taskId: string | null; visit: { bot: string; phase: 'go' | 'hand' | 'back'; until: number } | null };
/** Where Jarvis stands to hand a bot its new assignment: just beside the desk. */
const beside = (d: Desk): Point => ({ x: d.x + d.w + 16, y: d.y + 26 });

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
const same = (a?: Point, b?: Point) => !!a && !!b && a.x === b.x && a.y === b.y;
const deskStatus = (s: Status) => s !== 'idle' && s !== 'uploading';

/* ---------- component ---------- */

export function Office({ bots, selected, select, stats = {} }: { bots: OfficeBot[]; selected: string | null; select: (id: string) => void; stats?: OfficeStats }) {
  const handoffs = useRef<string[]>([]);
  const canvas = useRef<HTMLCanvasElement>(null);
  const layer = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  /** On phones the office is wider than the screen: glide sideways to a point (logical x). */
  const glideTo = (x: number, smooth = true) => {
    const box = scroller.current;
    if (!box || box.scrollWidth <= box.clientWidth + 2) return;
    box.scrollTo({ left: x / W * box.scrollWidth - box.clientWidth / 2, behavior: smooth && !reduced() ? 'smooth' : 'auto' });
  };
  const agents = useRef(new Map<string, Agent>());
  const live = useRef({ bots, selected, stats });
  live.current = { bots, selected, stats };

  // Desk when there is work, the studio while uploading, the café on a break.
  useEffect(() => {
    const still = reduced();
    const taken = new Set([...agents.current.values()].map(a => a.spot).filter((s): s is number => s !== null));
    bots.forEach((bot, index) => {
      const home = homes[bot.id] ?? spareDesks[index % spareDesks.length];
      const target = bot.status === 'uploading' ? STUDIO_SPOT : deskStatus(bot.status) ? seat(home) : null;
      let agent = agents.current.get(bot.id);
      if (agent) {
        // Reactions to what just changed: a tick and confetti for a finished report, a spark when work starts.
        const now = performance.now() / 1000;
        const doneId = bot.lastDone?.id ?? null;
        if (doneId && doneId !== agent.doneId) { agent.emote = { kind: 'done', at: now, until: now + 4 }; agent.burst = now; }
        else if (['working', 'producing'].includes(bot.status) && !['working', 'producing'].includes(agent.status)) agent.emote = { kind: 'go', at: now, until: now + 3 };
        agent.doneId = doneId; agent.status = bot.status;
        // a new assignment for a channel bot: Jarvis walks over to hand it off
        const fresh = bot.task && ['queued', 'running'].includes(bot.task.status) ? bot.task.id : null;
        if (fresh && fresh !== agent.taskId && bot.id !== 'jarvis' && homes[bot.id] && !still
          && !handoffs.current.includes(bot.id) && handoffs.current.length < 3) handoffs.current.push(bot.id);
        agent.taskId = bot.task?.id ?? null;
        if (agent.visit) return; // Jarvis finishes the handoff first, then goes back to what his status says
      }
      if (!agent) {
        const spot = target ? null : index % spots.length;
        agent = { pos: target ? { ...target } : { ...spots[spot!] }, path: [], seated: deskStatus(bot.status), walk: 0, restUntil: 0,
          spot, phone: index % 2 === 0, blinkAt: Math.random() * 4, status: bot.status, doneId: bot.lastDone?.id ?? null, emote: null, burst: 0,
          taskId: bot.task?.id ?? null, visit: null };
        if (spot !== null) taken.add(spot);
        agents.current.set(bot.id, agent);
        return;
      }
      if (target) {
        if (same(agent.path.at(-1), target) || (!agent.path.length && same(agent.pos, target))) return;
        if (agent.spot !== null) taken.delete(agent.spot);
        agent.spot = null; agent.seated = false;
        agent.path = still ? [] : route(agent.pos, target);
        if (still) { agent.pos = { ...target }; agent.seated = deskStatus(bot.status); }
      } else if (agent.seated || same(agent.pos, STUDIO_SPOT) || same(agent.path.at(-1), STUDIO_SPOT) || same(agent.path.at(-1), seat(home))) {
        const free = spots.findIndex((_, i) => !taken.has(i));
        agent.spot = free < 0 ? 0 : free; taken.add(agent.spot);
        agent.seated = false;
        agent.path = still ? [] : route(agent.pos, spots[agent.spot]);
        if (still) agent.pos = { ...spots[agent.spot] };
      }
    });
  }, [bots]);

  const opened = useRef(false);
  useEffect(() => {
    // The first time, wait for layout and jump; later, glide to the bot that was tapped.
    const first = !opened.current;
    opened.current = true;
    const id = window.setTimeout(() => {
      const agent = selected ? agents.current.get(selected) : undefined;
      if (agent) glideTo((agent.path.at(-1) ?? agent.pos).x, !first);
    }, first ? 200 : 0);
    return () => window.clearTimeout(id);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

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
    let frame = 0, last = performance.now(), lastDraw = 0, lastSpawn = 0;
    const still = reduced();
    const particles: Particle[] = [];
    const vacuum = { x: 40, dir: 1 };

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (now - lastDraw < 33) return; // about 30 fps is plenty for pixel art
      const dt = Math.min(.1, (now - last) / 1000); last = now; lastDraw = now;
      const t = now / 1000;
      const { bots: list, selected: sel, stats: wallStats } = live.current;
      const uploading = list.filter(bot => bot.status === 'uploading');

      // Jarvis' handoff walk: to the desk, a few seconds with the brief, then back
      const j = agents.current.get('jarvis'), jb = list.find(bot => bot.id === 'jarvis');
      if (j && jb && !still) {
        if (!j.visit && !j.path.length && handoffs.current.length) {
          const id = handoffs.current.shift()!;
          j.visit = { bot: id, phase: 'go', until: 0 }; j.seated = false; j.spot = null; j.restUntil = 0;
          j.path = route(j.pos, beside(homes[id]));
        } else if (j.visit && !j.path.length) {
          if (j.visit.phase === 'go') {
            j.visit.phase = 'hand'; j.visit.until = t + 3.5; j.emote = { kind: 'doc', at: t, until: t + 3.5 };
          } else if (j.visit.phase === 'hand' && t > j.visit.until) {
            j.visit.phase = 'back';
            let back = seat(homes.jarvis);
            if (!deskStatus(jb.status)) {
              const used = new Set([...agents.current.values()].map(x => x.spot));
              j.spot = Math.max(0, spots.findIndex((_, i) => !used.has(i))); back = spots[j.spot];
            }
            j.path = route(j.pos, back);
          } else if (j.visit.phase === 'back') {
            j.visit = null; j.seated = deskStatus(jb.status) && same(j.pos, seat(homes.jarvis)); j.restUntil = t + 8;
          }
        }
      }

      list.forEach((bot, index) => {
        const a = agents.current.get(bot.id);
        if (!a) return;
        const home = homes[bot.id] ?? spareDesks[index % spareDesks.length];
        if (a.path.length) {
          const target = a.path[0];
          const dx = target.x - a.pos.x, dy = target.y - a.pos.y, dist = Math.hypot(dx, dy), speed = 72 * dt;
          a.walk += dt * 12;
          if (dist <= speed) {
            a.pos = { ...target }; a.path.shift();
            if (!a.path.length) {
              if (deskStatus(bot.status) && same(target, seat(home)) && !a.visit) a.seated = true;
              a.restUntil = t + 8 + Math.random() * 14;
              a.phone = Math.random() < .5;
            }
          } else { a.pos = { x: a.pos.x + dx / dist * speed, y: a.pos.y + dy / dist * speed }; }
        } else if (bot.status === 'idle' && !a.seated && !a.visit && !still && t > a.restUntil && a.restUntil) {
          const used = new Set([...agents.current.values()].map(x => x.spot));
          const others = [...agents.current.values()].filter(x => x !== a && !x.seated).map(x => x.path.at(-1) ?? x.pos);
          const options = spots.map((_, i) => i).filter(i => !used.has(i) && others.every(o => Math.hypot(o.x - spots[i].x, o.y - spots[i].y) > 80));
          if (options.length) { a.spot = options[Math.floor(Math.random() * options.length)]; a.path = route(a.pos, spots[a.spot]); }
          a.restUntil = 0;
        } else if (bot.status === 'idle' && !a.restUntil) { a.restUntil = t + 6 + Math.random() * 10; }
        if (t > a.blinkAt + .15) a.blinkAt = t + 2 + Math.random() * 4;
      });

      // likes and hearts float up from the studio while uploading, and now and then from busy desks
      if (!still && now - lastSpawn > 450) {
        lastSpawn = now;
        if (uploading.length) particles.push({ x: 500 + Math.random() * 30, y: 430, born: t, kind: (['heart', 'like', 'play'] as const)[Math.floor(Math.random() * 3)], drift: Math.random() * 2 - 1 });
        const busy = list.filter(bot => bot.status === 'working' || bot.status === 'producing');
        if (busy.length && Math.random() < .25) {
          const d = homes[busy[Math.floor(Math.random() * busy.length)].id];
          if (d) particles.push({ x: d.x + d.w - 20, y: d.y - 22, born: t, kind: Math.random() < .5 ? 'heart' : 'like', drift: Math.random() * 2 - 1 });
        }
      }
      vacuum.x += vacuum.dir * 22 * dt * (still ? 0 : 1);
      if (vacuum.x > W - 30 || vacuum.x < 30) vacuum.dir *= -1;

      c.setTransform(1, 0, 0, 1, 0, 0);
      c.imageSmoothingEnabled = false;
      c.drawImage(base, 0, 0);
      c.setTransform(scale, 0, 0, scale, 0, 0);
      wall(c, t);
      clock(c);
      // strategy wall screen with a live chart
      rect(c, 396, 62, 172, 58, '#0f1117'); rect(c, 398, 64, 168, 54, '#151a2b');
      for (let i = 0; i < 3; i++) { rect(c, 402 + i * 26, 68, 22, 10, '#1f2640'); rect(c, 404 + i * 26, 71, 6 + Math.round(8 * (.5 + .5 * Math.sin(t * .8 + i))), 4, ['#d9463f', '#3987e5', '#24a88a'][i]); }
      c.strokeStyle = '#4fd8c4'; c.lineWidth = 1.5; c.beginPath();
      for (let i = 0; i <= 60; i++) { const px = 402 + i * 2.6, py = 108 - (i * .35 + 8 * Math.sin(i * .3 + t * .9) * .5 + 4 * Math.sin(i * .9 + t)); i ? c.lineTo(px, py) : c.moveTo(px, py); }
      c.stroke();
      const pending = list.reduce((n, bot) => n + bot.decisions, 0);
      if (pending) { rect(c, 540, 68, 22, 13, '#ffb300'); c.fillStyle = '#1d1206'; c.font = 'bold 9px Consolas, monospace'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText(pending + '!', 551, 75); }
      // ops: NOC screens and rack lights
      for (let i = 0; i < 2; i++) {
        rect(c, 772 + i * 52, 350, 46, 28, '#0f1117'); rect(c, 774 + i * 52, 352, 42, 24, '#101826');
        for (let k = 0; k < 5; k++) rect(c, 777 + i * 52 + k * 8, 370 - ((k * 13 + Math.floor(t * 2) + i * 5) % 14), 5, 2 + ((k * 13 + Math.floor(t * 2) + i * 5) % 14), k % 3 ? '#3ddc97' : '#ffb300');
      }
      for (const x of [880, 914]) for (let i = 0; i < 7; i++) rect(c, x + 21, 359 + i * 10, 2, 2, (Math.floor(t * 2 + x + i * 3) % 4) ? '#69f0ae' : '#1b5e20');
      // café: espresso steam, arcade screen
      for (let i = 0; i < 3; i++) { const k = (t * .6 + i / 3) % 1; c.globalAlpha = .55 * (1 - k); rect(c, 680 + Math.sin(t * 2 + i) * 2, 508 - k * 16, 2, 3, '#fff'); c.globalAlpha = 1; }
      rect(c, 921, 474, 20, 14, ['#ff5c8a', '#4fd8c4', '#ffcf35', '#7c8cff'][Math.floor(t * 1.5) % 4]); rect(c, 925 + Math.floor(t * 4) % 12, 480, 3, 3, '#fff');
      neon(c, 'CAFÉ', 728, 500, '#ff9f5a', 11, .9);
      // studio: ring light, phone on tripod, ON AIR
      const air = uploading.length > 0;
      glow(c, 512, 446, air ? 60 : 30, '#fff3d6', air ? .55 : .2);
      c.strokeStyle = air ? '#fffdf0' : '#a9a3b8'; c.lineWidth = 4; c.beginPath(); c.arc(512, 446, 17, 0, Math.PI * 2); c.stroke();
      rect(c, 511, 463, 2, 18, '#3a3446');
      rect(c, 454, 470, 2, 40, '#3a3446'); rect(c, 447, 458, 16, 12, '#14161d'); rect(c, 449, 460, 12, 8, air ? '#7fd0ff' : '#2a2f3d');
      if (air && Math.floor(t * 2) % 2) { c.fillStyle = '#ff3b3b'; c.beginPath(); c.arc(460, 461, 2, 0, Math.PI * 2); c.fill(); }
      rect(c, 578, 352, 48, 18, air ? '#3a0c12' : '#1b1f2a');
      if (air) neon(c, 'ON AIR', 602, 361, '#ff3b3b', 10, .85 + .15 * Math.sin(t * 8)); else { c.fillStyle = '#4a4458'; c.font = 'bold 10px Consolas, monospace'; c.textAlign = 'center'; c.fillText('ON AIR', 602, 362); }
      // a small robot vacuum keeps the corridor tidy
      c.fillStyle = '#e8e6ef'; c.beginPath(); c.ellipse(vacuum.x, 332, 8, 4, 0, 0, Math.PI * 2); c.fill();
      rect(c, vacuum.x - 2, 330, 4, 2, Math.floor(t * 3) % 2 ? '#3ddc97' : '#1b5e20');
      // plants sway
      for (const [px, py, big] of [[24, 284, false], [304, 284, false], [656, 284, false], [936, 284, true], [24, 590, true], [304, 590, false], [344, 590, false], [620, 590, false], [334, 120, false], [626, 280, false]] as const) plant(c, px, py, t, big);
      statScreen(c, 120, 66, channelColor.histold, wallStats.histold, t);
      statScreen(c, 752, 66, channelColor.shotsnip, wallStats.shotsnip, t);
      statScreen(c, 150, 350, channelColor.debugandchill, wallStats.debugandchill, t);

      // painter's order: things lower on screen are drawn last
      type Item = { y: number; draw: () => void };
      const items: Item[] = [];
      list.forEach((bot, index) => {
        const a = agents.current.get(bot.id);
        const home = homes[bot.id] ?? spareDesks[index % spareDesks.length];
        const look = looks[bot.id] ?? fallbackLook;
        const isSel = sel === bot.id;
        const blink = !!a && t > a.blinkAt;
        if (homes[bot.id]) items.push({ y: home.y + 1, draw: () => {
          chair(c, seat(home), home.accent);
          if (a?.seated) person(c, a.pos, look, { seated: true, walk: 0, type: bot.status === 'working' || bot.status === 'producing' ? (still ? 0 : t * 14) : 0,
            blink, bob: 0, selected: isSel, phone: false, cheer: false });
          deskShape(c, home);
          monitor(c, home, a?.seated ? bot.status : 'idle', t);
          deskProps(c, home, t, !!a?.seated);
          battery(c, home.x + home.w - 15, home.y + 12, bot.energy);
        } });
        if (a && !a.seated) {
          const atStudio = same(a.pos, STUDIO_SPOT) && !a.path.length;
          items.push({ y: a.pos.y, draw: () => person(c, a.pos, look, { seated: false, walk: a.path.length ? a.walk : 0, type: 0, blink,
            bob: a.path.length || still ? 0 : Math.round(Math.sin(t * 2 + index) * .6), selected: isSel,
            phone: !a.path.length && !atStudio && a.phone, cheer: atStudio && Math.floor(t) % 4 === 0 }) });
        }
      });
      items.sort((p, q) => p.y - q.y).forEach(item => item.draw());

      // evening and night: the office dims with IST time and screens, lamps and neon carry the light
      const ist = new Date(Date.now() + 330 * 60000);
      const dark = darkness(ist.getUTCHours() + ist.getUTCMinutes() / 60);
      if (dark > 0) {
        rect(c, 0, 56, W, H - 56, `rgba(10,14,38,${dark.toFixed(3)})`);
        c.save(); c.globalCompositeOperation = 'lighter';
        const k = dark / .42;
        for (const [lx, ly, r, col] of [[172, 180, 120, '#ffd9a0'], [804, 180, 120, '#ffd9a0'], [172, 470, 120, '#ffd9a0'], [790, 520, 110, '#ffb070'],
          [482, 90, 80, '#4fd8c4'], [800, 362, 60, '#3ddc97']] as const) glow(c, lx, ly, r, col, .12 * k);
        list.forEach(bot => {
          const d = homes[bot.id], a = agents.current.get(bot.id);
          if (d && a?.seated && bot.status !== 'idle') glow(c, d.x + d.w - 19, d.y - 6, 40, screenColor[bot.status], .3 * k);
        });
        if (uploading.length) glow(c, 512, 446, 80, '#fff3d6', .35 * k);
        c.restore();
      }

      // speech bubbles: a question while a decision waits, a warning for problems, short pops for news
      list.forEach(bot => {
        const a = agents.current.get(bot.id);
        if (!a) return;
        const top = a.pos.y - (a.seated ? 32 : 37);
        let kind: Emote | null = null, pop = 1;
        if (a.emote && t < a.emote.until) { kind = a.emote.kind; pop = t - a.emote.at; if (a.emote.until - t < .25) pop = (a.emote.until - t); }
        else if (bot.status === 'approval') kind = 'ask';
        else if (bot.status === 'alert' || bot.status === 'error') kind = 'alert';
        if (kind) bubble(c, a.pos.x + 10, top - 6, kind, t + a.pos.x, still ? 1 : pop);
        if (a.burst && !still) {
          for (let i = 0; i < 10; i++) particles.push({ x: a.pos.x, y: top, born: t, kind: 'spark', drift: (i - 4.5) / 2.2,
            color: ['#ffcf35', '#3ddc97', '#ff5c8a', '#7fb0ff'][i % 4] });
          a.burst = 0;
        }
      });

      for (let i = particles.length - 1; i >= 0; i--) {
        const pt = particles[i], age = t - pt.born;
        if (age > 2.2) { particles.splice(i, 1); continue; }
        c.globalAlpha = Math.max(0, 1 - age / 2.2);
        const px = pt.x + Math.sin(age * 3) * 3 + pt.drift * age * 6, py = pt.y - age * 26;
        if (pt.kind === 'heart') heart(c, px, py, '#ff5c8a');
        else if (pt.kind === 'like') { rect(c, px, py + 3, 3, 5, '#3987e5'); rect(c, px + 3, py + 2, 5, 6, '#3987e5'); rect(c, px + 4, py - 1, 2, 3, '#3987e5'); }
        else if (pt.kind === 'spark') { const sx = pt.x + pt.drift * age * 22, sy = pt.y - 18 * age + 30 * age * age; rect(c, sx, sy, 3, 3, pt.color ?? '#ffcf35'); }
        else { rect(c, px, py, 10, 7, '#d9463f'); rect(c, px + 4, py + 2, 1, 3, '#fff'); rect(c, px + 5, py + 3, 1, 1, '#fff'); }
        c.globalAlpha = 1;
      }

      // move the HTML name tags and chips with their bots
      const host = layer.current;
      if (host) list.forEach(bot => {
        const a = agents.current.get(bot.id);
        const tag = host.querySelector<HTMLElement>(`[data-bot="${bot.id}"]`);
        const chip = host.querySelector<HTMLElement>(`[data-chip="${bot.id}"]`);
        if (!a || !tag) return;
        const headY = a.pos.y - (a.seated ? 40 : 46) - (bot.id === 'debugandchill' ? 4 : 0);
        const width = host.clientWidth || 1;
        // a tag near the edge slides inward so it is never cut off
        const inside = (el: HTMLElement) => { const half = el.offsetWidth / 2 / width * 100 + .5; return Math.min(100 - half, Math.max(half, a.pos.x / W * 100)) + '%'; };
        tag.style.left = inside(tag); tag.style.top = (headY / H * 100) + '%';
        if (chip) {
          const d = homes[bot.id];
          chip.style.left = inside(chip);
          chip.style.top = ((a.seated && d ? d.y + (d.boss ? 42 : 36) : a.pos.y + 5) / H * 100) + '%';
        }
      });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, []);

  return <div className="office-wrap">
    <div className="office-rooms" role="group" aria-label="Jump to a room">
      {rooms.map(room => <button key={room.id} onClick={() => glideTo(room.x + room.w / 2)} style={{ ['--tag' as string]: room.color }}>
        <i aria-hidden="true" />{roomShort[room.id] ?? room.label}</button>)}
    </div>
    <div className="office-scroll" ref={scroller}>
    <div className="office-stage">
    <canvas ref={canvas} className="office-canvas" role="img"
      aria-label={'Bot office: ' + bots.map(bot => bot.name + ', ' + statusLabel[bot.status].toLowerCase()).join('; ')} />
    <div className="office-layer" ref={layer}>
      {bots.map(bot => <button key={bot.id} data-bot={bot.id} className={'office-tag ' + bot.status + (selected === bot.id ? ' on' : '')}
        style={{ ['--tag' as string]: bot.channel ? channelColor[bot.channel] : '#c9a7ff' }}
        onClick={() => select(bot.id)} aria-label={bot.name + ': ' + statusLabel[bot.status]} aria-pressed={selected === bot.id}>
        <i aria-hidden="true" />
        {bot.status === 'working' || bot.status === 'producing' ? <span className="office-think" aria-hidden="true"><b /><b /><b /></span> : null}
        {bot.name.replace(/ (analyst|producer|monitor)$/i, '')}
      </button>)}
      {bots.filter(bot => bot.chip).map(bot => <span key={bot.id} data-chip={bot.id} className={'office-chip ' + bot.status} aria-hidden="true">
        {bot.chip.length > 38 ? bot.chip.slice(0, 37) + '…' : bot.chip}</span>)}
    </div>
    </div>
    </div>
    <p className="office-hint" aria-hidden="true">Swipe to look around · tap a name for details</p>
  </div>;
}

/* ---------- page ---------- */

function Face({ id }: { id: string }) {
  const look = looks[id] ?? fallbackLook;
  return <span className="office-face" style={{ background: look.top, borderColor: look.hair }} aria-hidden="true"><i style={{ background: look.skin }} /></span>;
}

function Detail({ bot, time }: { bot: OfficeBot; time: Time }) {
  const manage = bot.channel ?? 'histold';
  return <section className="panel office-detail" aria-live="polite">
    <div className="panel-head"><div className="office-who">
      <Face id={bot.id} />
      <div><h2>{bot.name}</h2><p>{bot.role}{bot.channel ? ' · ' + channelName[bot.channel] : ''}</p></div></div>
      <span className={'status ' + statusTone[bot.status]}><span aria-hidden="true" />{statusLabel[bot.status]}</span></div>
    <div className="office-detail-body">
      {(bot.status === 'uploading' || bot.status === 'producing') && <div className="office-now">
        <small>{bot.status === 'uploading' ? 'In the content studio' : 'Pipeline running'} · {channelName[bot.channel ?? 'histold']}</small>
        <p>{bot.chip}</p>
      </div>}
      {bot.task ? <div className="office-now">
        <small>{bot.task.status === 'running' ? 'Working on' : bot.task.status === 'queued' ? 'Next up' : 'Last assignment'} · {channelName[bot.task.channel]}</small>
        <p>{bot.task.instruction.slice(0, 280)}</p>
        <small>{bot.task.stage || bot.task.status} · {bot.task.engine} · since {time(bot.task.created)} IST</small>
        {bot.task.error && <p className="control-note">{bot.task.error}</p>}
        {bot.task.events.length > 0 && <ul className="office-events">{bot.task.events.slice(0, 4).map((event, i) =>
          <li key={i}><time>{time(event.at)}</time>{event.note}</li>)}</ul>}
      </div> : bot.status !== 'uploading' && bot.status !== 'producing' && <p className="trace-muted">{bot.mission}</p>}
      {(bot.decisions > 0 || bot.problems > 0) && <p className="analytics-info">
        {bot.decisions > 0 && <>{bot.decisions} decision{bot.decisions > 1 ? 's' : ''} waiting for you. </>}
        {bot.problems > 0 && <>{bot.problems} open problem{bot.problems > 1 ? 's' : ''} found.</>}</p>}
      {bot.energy !== null && <div className="office-energy"><span>Energy</span>
        <b className={bot.energy >= .75 ? 'good' : bot.energy >= .4 ? 'mid' : 'low'}><i style={{ width: Math.round(bot.energy * 100) + '%' }} /></b>
        <small>{Math.round(bot.energy * bot.recent)} of the last {bot.recent} runs finished</small></div>}
      {bot.routines.length > 0 && <p className="trace-muted">Routines: {bot.routines.map(r => channelName[r.channel] + ' next ' + (r.next_at ? time(r.next_at) + ' IST' : 'soon')).join(' · ')}</p>}
      {bot.lastDone && <details><summary>Latest report · {time(bot.lastDone.updated)} IST</summary>
        <p className="assistant-reply">{bot.lastDone.report.slice(0, 1200)}</p></details>}
      <a className="action primary office-manage" href={'#/bots/' + manage}>Assign or manage in {channelName[manage]}</a>
    </div>
  </section>;
}

export function OfficePage({ data, time, busy, send, activity = {}, stats = {} }: { data: BotWorkspace; time: Time; busy: boolean; send?: Send;
  activity?: Activity; stats?: OfficeStats }) {
  const activityKey = JSON.stringify(activity);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const bots = useMemo(() => officeBots(data, activity), [data, activityKey]);
  const [picked, setPicked] = useState<string | null>(null);
  const selected = picked && bots.some(bot => bot.id === picked) ? picked
    : (bots.find(bot => bot.status === 'uploading') ?? bots.find(bot => bot.status === 'working') ?? bots.find(bot => bot.status !== 'idle') ?? bots[0])?.id ?? null;
  const bot = bots.find(row => row.id === selected);
  const counts = (['uploading', 'working', 'producing', 'approval', 'alert', 'error', 'queued', 'onduty', 'idle'] as const)
    .map(s => [s, bots.filter(b => b.status === s).length] as const).filter(([, n]) => n);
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
    <section className="panel office-panel"><Office bots={bots} selected={selected} select={setPicked} stats={stats} /></section>
    <div className="office-below">
        {bot && <Detail bot={bot} time={time} />}
        <section className="panel office-feed">
          <div className="panel-head"><div><h2>Office feed</h2><p>Latest steps from every bot, newest first.</p></div></div>
          {feed.length ? <ul>{feed.map((row, i) => <li key={row.id + i}>
            <time>{time(row.at)}</time>
            <span><b style={{ color: channelColor[row.channel] }}>{name(row.bot)}</b> <small>{channelName[row.channel]}</small><br />{row.note}</span>
          </li>)}</ul> : <p className="empty">Nothing yet.</p>}
        </section>
    </div>
    {labs.length > 0 && <GrowthLabs labs={labs} time={time} busy={busy} send={send} />}
    <section className="office-roster" aria-label="Bots">
      {bots.map(row => <button key={row.id} className={'office-card' + (row.id === selected ? ' on' : '')} onClick={() => {
        setPicked(row.id);
        if (window.matchMedia('(max-width: 760px)').matches) document.querySelector('.office-panel')?.scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth', block: 'start' });
      }}>
        <Face id={row.id} />
        <span><strong>{row.name}</strong><small>{row.chip || row.role}</small></span>
        <span className={'status ' + statusTone[row.status]}><span aria-hidden="true" />{statusLabel[row.status]}</span>
      </button>)}
    </section>
  </div>;
}
