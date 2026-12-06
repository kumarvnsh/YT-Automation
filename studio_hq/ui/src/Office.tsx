import { useEffect, useMemo, useRef, useState } from 'react';
import type { BotChannel, BotWorkspace } from './Bots';
import type { Send } from './Controls';
import { GrowthLabs, type GrowthView } from './GrowthLab';
import { artUrl, drawSprite, loadOfficeArt, pixelText, pixelTextWidth, roomProp, tile, tileFloor, type Direction, type OfficeArt } from './OfficeArt';
import { cameraTarget, easeCamera, overview, project, unproject, type OfficeMoment } from './OfficeEffects';
import { officeRoute } from './OfficeNavigation';
import { drawRoomFixtures, drawRoomDesk, drawRoomChair, drawRoomMonitor, channelAtlases } from './OfficeRooms';

/**
 * The bot office: a small pixel-art social media agency. Each channel has a pod, Jarvis runs the strategy room,
 * Operations watches the NOC screens, and the content studio lights up ON AIR while a channel is uploading.
 * Bots with work sit at their desk (monitor = state); idle bots take a break in the café.
 * 32px sprite and tile atlases on one canvas; names and status chips stay accessible HTML.
 */

type Time = (value: string | null) => string;
type ChannelId = 'histold' | 'shotsnip' | 'debugandchill';
type Task = BotChannel['tasks'][number];
type Status = 'uploading' | 'working' | 'producing' | 'approval' | 'alert' | 'error' | 'queued' | 'onduty' | 'idle';
type Point = { x: number; y: number };

const W = 960, H = 600;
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
const seat = (desk: Desk): Point => ({ x: desk.x + (desk.boss ? 30 : 26), y: desk.y + 4 });
const STUDIO_SPOT: Point = { x: 512, y: 486 };

/** Café and corridor break spots, ordered so neighbours in the list are in different corners. */
const spots: Point[] = [
  { x: 706, y: 584 }, { x: 300, y: 320 }, { x: 852, y: 552 }, { x: 600, y: 324 }, { x: 760, y: 584 },
  { x: 902, y: 586 }, { x: 150, y: 320 }, { x: 930, y: 518 }, { x: 812, y: 588 }, { x: 420, y: 326 },
];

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
const shadow = (c: Ctx, x: number, y: number, w: number, h = 3) => {
  c.save(); c.shadowColor = '#17132355'; c.shadowBlur = 8; c.shadowOffsetY = 2;
  rect(c, x, y, w, h, '#17132330'); c.restore();
};

function glow(c: Ctx, x: number, y: number, r: number, color: string, alpha = .35) {
  const g = c.createRadialGradient(x, y, 0, x, y, r);
  g.addColorStop(0, color); g.addColorStop(1, 'transparent');
  c.globalAlpha = alpha; c.fillStyle = g; c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2); c.fill(); c.globalAlpha = 1;
}

function neon(c: Ctx, text: string, x: number, y: number, color: string, size = 13, flicker = 1) {
  c.save();
  const scale = size >= 12 ? 2 : 1;
  c.shadowColor = color; c.shadowBlur = 6 * flicker; c.globalAlpha = .55 + .45 * flicker;
  pixelText(c, text, x, y, color, scale);
  c.shadowBlur = 0; c.globalAlpha = 1; pixelText(c, text, x, y, color, scale);
  c.restore();
}

function heart(c: Ctx, x: number, y: number, color: string) {
  const px = [[1, 0], [3, 0], [0, 1], [1, 1], [2, 1], [3, 1], [4, 1], [0, 2], [1, 2], [2, 2], [3, 2], [4, 2], [1, 3], [2, 3], [3, 3], [2, 4]];
  c.fillStyle = color; for (const [a, b] of px) c.fillRect(Math.round(x) + a * 2, Math.round(y) + b * 2, 2, 2);
}


function floor(c: Ctx, room: Room, art: OfficeArt | null) {
  const { x, y, w, h } = room;
  if (tileFloor(c, art, { oak: 0, carpet: 1, studio: 2, cafe: 3 }[room.floor], x, y, w, h)) return;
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
  shadow(c, x + 3, y + 4, w, h);
  rect(c, x, y, w, h, 'rgba(190,225,255,.35)');
  if (h > w) { rect(c, x + w, y, 3, h, '#14253640'); rect(c, x + 1, y + 8, 1, Math.max(0, h - 16), '#d4f6ff'); }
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
function statScreen(c: Ctx, art: OfficeArt | null, channel: ChannelId, x: number, y: number, color: string, stat: { posts: number | null; views: number | null; viewsLabel: string } | undefined, t: number) {
  roomProp(c, art, channelAtlases[channel], 2, x - 6, y - 5, 106, 38, 'stretch');
  rect(c, x, y, 92, 28, '#101826');
  rect(c, x, y, 92, 1, color);
  c.save();
  const val = (n: number | null) => n === null ? '--' : compact.format(n);
  pixelText(c, val(stat?.posts ?? null), x + 5, y + 9, color, 1, 'left');
  pixelText(c, 'POSTS 24H', x + 38, y + 9, '#c8d0e2', 1, 'left');
  pixelText(c, val(stat?.views ?? null), x + 5, y + 20, '#fff', 1, 'left');
  pixelText(c, stat?.viewsLabel ?? 'VIEWS', x + 38, y + 20, '#c8d0e2', 1, 'left');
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

function drawStatic(c: Ctx, art: OfficeArt | null) {
  rect(c, 0, 0, W, H, '#a9b0ba');
  // corridor: polished concrete with a runner
  for (let i = 0; i < W; i += 48) rect(c, i, 290, 47, 50, i % 96 ? '#b7bec7' : '#b1b8c2');
  rect(c, 0, 306, W, 18, '#3f4658'); rect(c, 0, 306, W, 1, '#596178'); rect(c, 0, 323, W, 1, '#2c3242');
  for (let i = 8; i < W; i += 32) rect(c, i, 314, 14, 2, '#ffcf35');
  for (const room of rooms) floor(c, room, art);
  // Vertical wall faces, bevels, baseboards and ambient floor shadows give each room height.
  for (const room of rooms) {
    const wallTile = room.id === 'command' ? 5 : room.id === 'debugandchill' ? 6 : room.id === 'ops' ? 7 : 4;
    const segments = room.top ? [[room.x, room.w]] : [[room.x, room.w / 2 - 36], [room.x + room.w / 2 + 36, room.w / 2 - 36]];
    for (const [x, w] of segments) {
      c.save(); c.beginPath(); c.rect(x, room.y, w, 36); c.clip();
      rect(c, x, room.y, w, 36, '#60586d');
      for (let px = x; px < x + w; px += 32) tile(c, art, wallTile, px, room.y, 32, 36);
      c.restore();
      rect(c, x, room.y, w, 3, '#ebe1d5'); rect(c, x, room.y + 33, w, 3, '#302b40');
      shadow(c, x + 2, room.y + 36, w, 5);
    }
  }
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
      const w = pixelTextWidth(room.label) + 18;
      rect(c, room.x + 12, room.y + 14, w, 18, '#1b1f2a'); rect(c, room.x + 12, room.y + 14, 3, 18, room.color);
      pixelText(c, room.label, room.x + 21, room.y + 23, room.color, 1, 'left');
    }
  }
  drawRoomFixtures(c, art);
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

type Agent = { pos: Point; path: Point[]; seated: boolean; walk: number; direction: Direction; restUntil: number; spot: number | null; phone: boolean; blinkAt: number;
  status: Status; doneId: string | null; emote: { kind: Emote; at: number; until: number } | null; burst: number;
  taskId: string | null; visit: { bot: string; phase: 'go' | 'hand' | 'back'; until: number } | null };
/** Where Jarvis stands to hand a bot its new assignment: just beside the desk. */
const beside = (d: Desk): Point => ({ x: d.x + d.w + 16, y: d.y + 26 });

const route = officeRoute;

const reduced = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const same = (a?: Point, b?: Point) => !!a && !!b && a.x === b.x && a.y === b.y;
const deskStatus = (s: Status) => s !== 'idle' && s !== 'uploading';

/* ---------- component ---------- */

export function Office({ bots, selected, select, stats = {}, moments = [], focusRequest = null }: {
  bots: OfficeBot[]; selected: string | null; select: (id: string) => void; stats?: OfficeStats; moments?: OfficeMoment[];
  focusRequest?: { id: string; version: number } | null;
}) {
  const art = useRef<OfficeArt | null>(null);
  const [artStatus, setArtStatus] = useState('Loading office art…');
  const [artVersion, setArtVersion] = useState(0);
  const [following, setFollowing] = useState<string | null>(null);
  const [celebration, setCelebration] = useState<OfficeMoment | null>(null);
  const camera = useRef({ ...overview });
  const seenMoments = useRef(new Set<string>());
  const celebrationUntil = useRef(0);
  const celebrationBurst = useRef(false);
  const alarms = bots.reduce((n, bot) => n + bot.problems + (bot.status === 'error' ? 1 : 0), 0);
  useEffect(() => {
    let canceled = false;
    loadOfficeArt().then(images => {
      if (canceled) return;
      art.current = images; setArtStatus(''); setArtVersion(value => value + 1);
    }).catch(() => { if (!canceled) setArtStatus('Office art could not load. Reload to try again.'); });
    return () => { canceled = true; };
  }, []);
  useEffect(() => {
    // Remember across navigation and refreshes in this tab; never replay a spike on every poll.
    try { for (const id of JSON.parse(sessionStorage.getItem('office-seen-spikes') ?? '[]')) seenMoments.current.add(String(id)); } catch { /* Storage can be disabled. */ }
    const fresh = moments.find(moment => !seenMoments.current.has(moment.id));
    for (const moment of moments) seenMoments.current.add(moment.id);
    try { sessionStorage.setItem('office-seen-spikes', JSON.stringify([...seenMoments.current].slice(-200))); } catch { /* In-memory dedupe remains. */ }
    if (fresh) { setCelebration(fresh); celebrationUntil.current = performance.now() + 8000; celebrationBurst.current = true; }
  }, [moments]);
  useEffect(() => {
    if (!celebration) return;
    const timer = window.setTimeout(() => setCelebration(null), 8000);
    return () => window.clearTimeout(timer);
  }, [celebration]);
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
  const live = useRef({ bots, selected, stats, following, alarms });
  live.current = { bots, selected, stats, following, alarms };

  // Desk when there is work, the studio while uploading, the café on a break.
  useEffect(() => {
    const still = reduced();
    const taken = new Set([...agents.current.values()].map(a => a.spot).filter((s): s is number => s !== null));
    bots.forEach((bot, index) => {
      const home = homes[bot.id] ?? homes.histold;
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
        agent = { pos: target ? { ...target } : { ...spots[spot!] }, path: [], seated: deskStatus(bot.status), walk: 0, direction: 'down', restUntil: 0,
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

  useEffect(() => {
    if (!focusRequest) return;
    setFollowing(focusRequest.id);
    glideTo(W / 2);
    const timer = window.setTimeout(() => setFollowing(null), 12000);
    return () => window.clearTimeout(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusRequest?.id, focusRequest?.version]);

  useEffect(() => {
    const el = canvas.current!;
    const c = el.getContext('2d')!;
    const scale = Math.min(2, Math.max(1, Math.ceil(window.devicePixelRatio || 1)));
    el.width = W * scale; el.height = H * scale;
    const base = document.createElement('canvas');
    base.width = W * scale; base.height = H * scale;
    const b = base.getContext('2d')!;
    b.scale(scale, scale); b.imageSmoothingEnabled = false;
    drawStatic(b, art.current);
    let frame = 0, last = performance.now(), lastDraw = 0, lastSpawn = 0;
    const particles: Particle[] = [];
    const vacuum = { x: 40, dir: 1 };

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (now - lastDraw < 33) return; // about 30 fps is plenty for pixel art
      const dt = Math.min(.1, (now - last) / 1000); last = now; lastDraw = now;
      const t = now / 1000;
      const still = reduced();
      const { bots: list, selected: sel, stats: wallStats, following: follow, alarms: alarmCount } = live.current;
      if (still) particles.length = 0;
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
        const home = homes[bot.id] ?? homes.histold;
        if (still && a.path.length) {
          a.pos = { ...a.path.at(-1)! }; a.path = [];
          a.seated = deskStatus(bot.status) && same(a.pos, seat(home));
        }
        if (a.path.length) {
          const target = a.path[0];
          const dx = target.x - a.pos.x, dy = target.y - a.pos.y, dist = Math.hypot(dx, dy), speed = 72 * dt;
          a.direction = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'down' : 'up');
          a.walk += dt / .12;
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
      c.clearRect(0, 0, el.width, el.height);
      const target = cameraTarget(follow ? agents.current.get(follow)?.pos : undefined);
      camera.current = easeCamera(camera.current, target, dt, still);
      const cam = camera.current;
      el.dataset.zoom = cam.zoom.toFixed(3); el.dataset.following = follow ?? '';
      el.dataset.alarm = String(alarmCount > 0); el.dataset.celebrating = String(now < celebrationUntil.current);
      c.setTransform(scale * cam.zoom, 0, 0, scale * cam.zoom, scale * (W / 2 - cam.x * cam.zoom), scale * (H / 2 - cam.y * cam.zoom));
      c.drawImage(base, 0, 0, W, H);
      // Freeze all decorative motion when the system requests reduced motion.
      const visualTime = still ? 0 : t;
      wall(c, visualTime);
      clock(c);
      // strategy wall screen with a live chart
      roomProp(c, art.current, 'strategy-props', 2, 396, 62, 172, 62, 'stretch');
      rect(c, 410, 74, 144, 35, '#111a28');
      for (let i = 0; i < 3; i++) { rect(c, 414 + i * 26, 76, 22, 10, '#1f2640'); rect(c, 416 + i * 26, 79, 6 + Math.round(8 * (.5 + .5 * Math.sin(visualTime * .8 + i))), 4, ['#d9463f', '#3987e5', '#24a88a'][i]); }
      c.strokeStyle = '#4fd8c4'; c.lineWidth = 1.5; c.beginPath();
      for (let i = 0; i <= 60; i++) { const px = 414 + i * 2.2, py = 108 - (i * .35 + 8 * Math.sin(i * .3 + visualTime * .9) * .5 + 4 * Math.sin(i * .9 + visualTime)); i ? c.lineTo(px, py) : c.moveTo(px, py); }
      c.stroke();
      const pending = list.reduce((n, bot) => n + bot.decisions, 0);
      if (pending) { rect(c, 540, 68, 22, 13, '#ffb300'); pixelText(c, pending + '!', 551, 75, '#1d1206'); }
      // Live NOC indicators sit inside the new three-monitor wall asset.
      for (let i = 0; i < 3; i++) for (let k = 0; k < 4; k++) {
        const height = 3 + (k * 5 + Math.floor(visualTime * 2) + i * 3) % 9;
        rect(c, 781 + i * 30 + k * 5, 371 - height, 3, height, live.current.alarms ? '#ff6276' : k % 3 ? '#3ddc97' : '#ffb300');
      }
      for (const x of [878, 914]) for (let i = 0; i < 6; i++) rect(c, x + 20, 369 + i * 9, 2, 2,
        live.current.alarms ? '#ff6276' : (Math.floor(visualTime * 2 + x + i * 3) % 4) ? '#69f0ae' : '#1b5e20');
      // Real pixel equipment carries the studio; small live overlays mark recording and café steam.
      for (let i = 0; i < 3; i++) {
        const k = (visualTime * .6 + i / 3) % 1;
        c.globalAlpha = .45 * (1 - k); rect(c, 696 + Math.sin(visualTime * 2 + i) * 2, 501 - k * 14, 1, 3, '#fff'); c.globalAlpha = 1;
      }
      neon(c, 'CAFÉ', 724, 478, '#ffba80', 11, .9);
      const air = uploading.length > 0;
      glow(c, 512, 444, air ? 54 : 26, '#fff3d6', air ? .32 : .08);
      if (air && (still || Math.floor(visualTime * 2) % 2)) rect(c, 521, 523, 2, 2, '#ff6276');
      pixelText(c, 'ON AIR', 602, 362, air ? '#fff0dc' : '#6d3f53');
      // a small robot vacuum keeps the corridor tidy
      c.fillStyle = '#e8e6ef'; c.beginPath(); c.ellipse(vacuum.x, 332, 8, 4, 0, 0, Math.PI * 2); c.fill();
      rect(c, vacuum.x - 2, 330, 4, 2, Math.floor(visualTime * 3) % 2 ? '#3ddc97' : '#1b5e20');
      // plants sway
      for (const [px, py, big] of [[24, 284, false], [304, 284, false], [656, 284, false], [936, 284, true], [24, 590, true], [304, 590, false], [344, 590, false], [620, 590, false], [334, 120, false], [626, 280, false]] as const) {
        const channel = px < 320 ? (py > 340 ? 'debugandchill' : 'histold') : px > 640 && py < 340 ? 'shotsnip' : null;
        const atlas = channel ? channelAtlases[channel] : px > 640 ? 'operations-props' : 'strategy-props';
        const index = channel ? 8 : px > 640 ? 14 : 11;
        roomProp(c, art.current, atlas, index, px - (big ? 12 : 9), py - (big ? 38 : 28), big ? 24 : 18, big ? 38 : 28);
      }
      statScreen(c, art.current, 'histold', 120, 66, channelColor.histold, wallStats.histold, visualTime);
      statScreen(c, art.current, 'shotsnip', 752, 66, channelColor.shotsnip, wallStats.shotsnip, visualTime);
      statScreen(c, art.current, 'debugandchill', 150, 350, channelColor.debugandchill, wallStats.debugandchill, visualTime);

      // painter's order: things lower on screen are drawn last
      type Item = { y: number; draw: () => void };
      const items: Item[] = [];
      drawRoomFixtures(c, art.current, items);
      list.forEach((bot, index) => {
        const a = agents.current.get(bot.id);
        const home = homes[bot.id] ?? homes.histold;
        const isSel = sel === bot.id;
        if (homes[bot.id]) items.push({ y: home.y + 1, draw: () => {
          if (!drawRoomChair(c, art.current, bot.id, seat(home))) chair(c, seat(home), home.accent);
          if (a?.seated) drawSprite(c, art.current, bot.id, a.pos.x, a.pos.y, 'down', 0, true, isSel);
          if (!drawRoomDesk(c, art.current, bot.id, home)) deskShape(c, home);
          const status = a?.seated ? bot.status : 'idle';
          if (!drawRoomMonitor(c, art.current, bot.id, home, status, visualTime, screenColor[status])) monitor(c, home, status, visualTime);
          deskProps(c, home, visualTime, !!a?.seated);
          battery(c, home.x + home.w - 15, home.y + 12, bot.energy);
        } });
        if (a && !a.seated) {
          items.push({ y: a.pos.y, draw: () => drawSprite(c, art.current, bot.id, a.pos.x, a.pos.y, a.direction, a.path.length && !still ? Math.floor(a.walk) : 0, false, isSel) });
        }
      });
      items.sort((p, q) => p.y - q.y).forEach(item => item.draw());

      // Real operations problems light every room; a slow pulse avoids a strobing alarm.
      if (alarmCount) {
        const strength = still ? .1 : .08 + .04 * (.5 + .5 * Math.sin(t * 2));
        rect(c, 0, 56, W, H - 56, `rgba(230,48,65,${strength})`);
        for (const room of rooms) {
          const x = room.x + room.w - 18;
          glow(c, x, room.y + 12, 64, '#ff465c', still ? .3 : .22 + strength);
          rect(c, x - 4, room.y + 8, 8, 6, '#ff465c'); rect(c, x - 2, room.y + 7, 4, 2, '#ffe1d9');
        }
      }
      if (celebrationBurst.current) {
        celebrationBurst.current = false;
        if (!still) for (let i = 0; i < 100; i++) particles.push({ x: 20 + i * 9.2, y: 74 + (i % 7) * 8, born: t, kind: 'spark',
          drift: ((i * 7) % 19 - 9) / 4, color: ['#ffcf35', '#3ddc97', '#ff5c8a', '#c9a7ff'][i % 4] });
      }
      if (now < celebrationUntil.current) for (const room of rooms) {
        rect(c, room.x + 8, room.y + 2, room.w - 16, 2, '#ffe6a0');
      }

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
        if (kind) bubble(c, a.pos.x + 10, top - 6, kind, visualTime + a.pos.x, still ? 1 : pop);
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
        const screen = project({ x: a.pos.x, y: headY }, cam);
        const visible = screen.x >= 0 && screen.x <= W && screen.y >= 0 && screen.y <= H;
        tag.style.visibility = visible ? 'visible' : 'hidden';
        tag.style.pointerEvents = visible ? 'auto' : 'none';
        tag.tabIndex = visible ? 0 : -1;
        const inside = (el: HTMLElement) => { const half = el.offsetWidth / 2 / width * 100 + .5; return Math.min(100 - half, Math.max(half, screen.x / W * 100)) + '%'; };
        tag.style.left = inside(tag); tag.style.top = Math.max(tag.offsetHeight / (host.clientHeight || 1) * 100, screen.y / H * 100) + '%';
        if (chip) {
          const d = homes[bot.id];
          chip.style.left = inside(chip);
          chip.style.visibility = visible ? 'visible' : 'hidden';
          chip.style.top = (project({ x: a.pos.x, y: a.seated && d ? d.y + (d.boss ? 42 : 36) : a.pos.y + 5 }, cam).y / H * 100) + '%';
        }
      });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [artVersion]);

  return <div className="office-wrap" onKeyDown={event => { if (event.key === 'Escape') setFollowing(null); }}>
    <div className="office-camera-tools">
      <span>{following ? 'Following ' + (bots.find(bot => bot.id === following)?.name ?? following) : 'Office overview'} · 5 workstations + lounges</span>
      <button type="button" className="action" onClick={() => { setFollowing(null); glideTo(W / 2); }} disabled={!following}>Overview <kbd>Esc</kbd></button>
    </div>
    {artStatus && <p className="office-art-status" role="status">{artStatus}</p>}
    <div className="office-moments" role="status" aria-live="polite">
      {alarms > 0 && <p className="office-alarm-note">Operations needs attention · {alarms} open {alarms === 1 ? 'issue' : 'issues'}</p>}
      {celebration && <p className="office-celebration-note">Breakout in {channelName[celebration.channel]} · {celebration.title} · {celebration.ratio.toFixed(1)}× typical views at the same age</p>}
    </div>
    <div className="office-rooms" role="group" aria-label="Jump to a room">
      {rooms.map(room => <button key={room.id} onClick={() => { setFollowing(null); glideTo(room.x + room.w / 2); }} style={{ ['--tag' as string]: room.color }}>
        <i aria-hidden="true" />{roomShort[room.id] ?? room.label}</button>)}
    </div>
    <div className="office-scroll" ref={scroller}>
    <div className="office-stage">
    <canvas ref={canvas} className="office-canvas" role="img"
      onClick={event => {
        const box = event.currentTarget.getBoundingClientRect();
        const p = unproject({ x: (event.clientX - box.left) / box.width * W, y: (event.clientY - box.top) / box.height * H }, camera.current);
        const hit = [...agents.current.entries()].sort((a, b) => b[1].pos.y - a[1].pos.y)
          .find(([, a]) => Math.abs(a.pos.x - p.x) <= 24 && p.y >= a.pos.y - 48 && p.y <= a.pos.y + 5);
        if (hit) select(hit[0]); else setFollowing(null);
      }}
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
    <p className="office-hint" aria-hidden="true">Swipe to explore · tap a bot to follow · Overview to return</p>
  </div>;
}

/* ---------- page ---------- */

function Face({ id }: { id: string }) {
  return <span className="office-sprite-face" style={{ backgroundImage: `url("${artUrl(id)}")` }} aria-hidden="true" />;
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

export function OfficePage({ data, time, busy, send, activity = {}, stats = {}, moments = [] }: { data: BotWorkspace; time: Time; busy: boolean; send?: Send;
  activity?: Activity; stats?: OfficeStats; moments?: OfficeMoment[] }) {
  const activityKey = JSON.stringify(activity);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const bots = useMemo(() => officeBots(data, activity), [data, activityKey]);
  const [picked, setPicked] = useState<string | null>(null);
  const [focusRequest, setFocusRequest] = useState<{ id: string; version: number } | null>(null);
  const pickBot = (id: string) => { setPicked(id); setFocusRequest(value => ({ id, version: (value?.version ?? 0) + 1 })); };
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
    <section className="panel office-panel"><Office bots={bots} selected={selected} select={pickBot} stats={stats} moments={moments} focusRequest={focusRequest} /></section>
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
        pickBot(row.id);
        if (window.matchMedia('(max-width: 760px)').matches) document.querySelector('.office-panel')?.scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth', block: 'start' });
      }}>
        <Face id={row.id} />
        <span><strong>{row.name}</strong><small>{row.chip || row.role}</small></span>
        <span className={'status ' + statusTone[row.status]}><span aria-hidden="true" />{statusLabel[row.status]}</span>
      </button>)}
    </section>
  </div>;
}
