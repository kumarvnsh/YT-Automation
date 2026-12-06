const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const output = path.resolve(__dirname, '../../../output/dashboard-checks');
const port = Number(process.env.OFFICE_TEST_PORT || 5187);
const url = `http://127.0.0.1:${port}`;
let server, browser;
process.on('exit', () => server?.kill());
fs.mkdirSync(output, { recursive: true });
const names = { jarvis: 'Jarvis', histold: 'Histold analyst', shotsnip: 'Shotsnip analyst', debugandchill: 'Debug and Chill producer', operations: 'Operations monitor' };
const bot = id => ({ id, name: names[id], role: id === 'jarvis' ? 'Strategist' : 'Channel specialist', mission: 'Keep the studio moving.' });
const task = (id, status = 'running') => ({ id: id + '-task', bot: id, engine: 'analyst', status, stage: 'Researching the next video', instruction: 'Prepare the next publishing brief.', created: new Date().toISOString(), updated: new Date().toISOString(), error: null, has_report: false, report: '', events: [] });
const channel = id => ({ bots: [bot('jarvis'), bot(id), bot('operations')], tasks: [], notes: {}, routines: [], decisions: [], problems: [] });
const snapshot = {
  generated_at: new Date().toISOString(), channels: [], activity: [], archives: [], controls_enabled: false, commands: [], approvals: [], backup_at: null,
  health: { queue_available: true, waiting: 0, attention: 0, scheduler_status: 'Active', scheduler_at: null, scheduler_enabled: true, scheduler_hold: false, manual_jobs: [] },
  storage: { free: 100e9, total: 500e9, drive_only: 0, archive_count: 0 },
  operations: { archive: { at: null, copied: 0, errors: 0 }, cleanup: { at: null, status: 'ok', removed: 0, bytes_removed: 0, channel: null }, raw: { removed: 0, bytes_removed: 0 } },
  phase3: { bots: { scope: 'Local browser verification', channels: Object.fromEntries(['histold', 'shotsnip', 'debugandchill'].map(id => [id, channel(id)])) } },
  histold_live: { run: { running: true, current: 'script', current_label: 'Writing the next story' } },
  shotsnip_workspace: { live: { phase: 'uploading', label: 'Uploading a clip' } },
};
snapshot.phase3.bots.channels.histold.tasks = [task('jarvis'), task('histold')];
snapshot.phase3.bots.channels.histold.routines = [{ bot: 'operations', engine: 'analyst', instruction: 'Check services', interval: 3600, next_at: new Date(Date.now() + 60000).toISOString() }];

(async () => {
  server = spawn(process.execPath, [path.join(path.dirname(require.resolve('vite/package.json')), 'bin/vite.js'), 'preview', '--host', '127.0.0.1', '--port', String(port), '--strictPort'], { cwd: path.resolve(__dirname, '..'), windowsHide: true, stdio: 'pipe' });
  let ready = false;
  for (let i = 0; i < 100; i++) {
    if (server.exitCode !== null) throw new Error('Office test server exited: choose an unused OFFICE_TEST_PORT');
    try { ready = (await fetch(url)).ok; } catch {}
    if (ready) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.ok(ready, 'Office test server did not start');
  browser = await chromium.launch({ channel: process.env.OFFICE_BROWSER_CHANNEL || 'chrome', headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/snapshot', route => route.fulfill({ json: snapshot }));
  await page.goto(url + '/#/bots/office');
  await page.waitForSelector('.office-tag');
  await page.waitForFunction(() => !document.querySelector('.office-art-status'));
  await page.waitForFunction(() => document.querySelector('canvas').dataset.zoom === '1.000');
  const palettes = await page.evaluate(async () => {
    const report = {};
    for (const id of ['jarvis', 'histold', 'shotsnip', 'debugandchill', 'operations',
      'strategy-props', 'studio-props', 'operations-props', 'histold-props', 'shotsnip-props', 'debugandchill-props', 'common-props']) {
      const image = new Image(); image.src = `/office/${id}.png`; await image.decode();
      const canvas = document.createElement('canvas'); canvas.width = canvas.height = image.width;
      const c = canvas.getContext('2d'); c.drawImage(image, 0, 0);
      const rgba = c.getImageData(0, 0, image.width, image.height).data, colors = new Set(), alphas = new Set();
      for (let i = 0; i < rgba.length; i += 4) { alphas.add(rgba[i + 3]); if (rgba[i + 3]) colors.add(`${rgba[i]},${rgba[i + 1]},${rgba[i + 2]}`); }
      const frames = [];
      const occupiedCells = [];
      const cell = image.width / 4;
      for (let i = 0; i < 16; i++) {
        const data = c.getImageData(i % 4 * cell, Math.floor(i / 4) * cell, cell, cell).data;
        let count = 0; for (let p = 3; p < data.length; p += 4) if (data[p]) count++;
        occupiedCells.push(count);
      }
      for (let row = 0; row < 4; row++) {
        const a = c.getImageData(0, row * cell, cell, cell).data, b = c.getImageData(cell, row * cell, cell, cell).data;
        let difference = 0; for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) difference++;
        frames.push(difference);
      }
      report[id] = { colors: colors.size, alpha: [...alphas].sort(), occupiedCells, frameDifferences: frames };
    }
    return report;
  });
  for (const [id, data] of Object.entries(palettes)) {
    assert.ok(data.colors <= (id.endsWith('-props') ? 64 : 16), id + ' exceeds its palette limit');
    assert.deepEqual(data.alpha, [0, 255]);
    assert.ok(data.occupiedCells.every(n => n > 20), id + ' has an empty cell');
    if (!id.endsWith('-props')) assert.ok(data.frameDifferences.every(n => n > 20), id + ' has missing walk frames');
  }
  const roverStart = await page.locator('canvas').getAttribute('data-rover-x');
  await page.waitForFunction(start => document.querySelector('canvas').dataset.roverX !== start, roverStart);
  assert.ok(await page.locator('canvas').evaluate(canvas => {
    const c = canvas.getContext('2d'), p = c.getImageData(400 / 960 * canvas.width, 316 / 600 * canvas.height, 1, 1).data;
    return p[0] > p[2] + 10 && p[3] === 255;
  }), 'The common corridor should have warm indoor flooring');
  await page.locator('.office-panel').screenshot({ path: output + '/office-upgraded-overview.png' });
  await page.locator('[data-bot="histold"]').click();
  await page.waitForFunction(() => Number(document.querySelector('canvas').dataset.zoom) > 1.63);
  await page.locator('.office-panel').screenshot({ path: output + '/office-upgraded-follow.png' });
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => Number(document.querySelector('canvas').dataset.zoom) < 1.01);
  // Clicking the actual sprite, not just its label, also selects and follows it.
  await page.locator('canvas').click({ position: { x: 66 / 960 * (await page.locator('canvas').boundingBox()).width, y: 110 / 600 * (await page.locator('canvas').boundingBox()).height } });
  await page.waitForFunction(() => document.querySelector('canvas').dataset.following === 'histold');
  await page.getByRole('button', { name: 'Overview Esc' }).click();
  await page.waitForFunction(() => Number(document.querySelector('canvas').dataset.zoom) < 1.01);

  snapshot.phase3.bots.channels.histold.problems = [{ key: 'worker', title: 'Worker offline', plain: 'Publishing worker needs attention.', evidence: 'Health check failed', last_seen: new Date().toISOString(), fix: { state: 'pending', label: 'Awaiting repair' } }];
  snapshot.video_insights = { histold: { status: 'connected', checked_at: new Date().toISOString(), breakouts: [{ id: 'breakout-1', title: 'The story that broke out', published: new Date().toISOString(), day: 2, views: 2500, typical: 1000, ratio: 2.5, reasons: ['Above typical at the same age'] }] } };
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await page.waitForSelector('.office-alarm-note'); await page.waitForSelector('.office-celebration-note');
  await page.waitForFunction(() => document.querySelector('canvas').dataset.alarm === 'true');
  await page.locator('.office-panel').screenshot({ path: output + '/office-upgraded-events.png' });
  await page.waitForSelector('.office-celebration-note', { state: 'detached', timeout: 12000 });
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await page.waitForTimeout(500);
  assert.equal(await page.locator('.office-celebration-note').count(), 0, 'Spike replayed on polling');
  snapshot.phase3.bots.channels.histold.problems = [];
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('canvas').dataset.alarm === 'false');

  for (const width of [375, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 1000 }); await page.waitForTimeout(150);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Horizontal overflow at ${width}`);
    if (width === 375) {
      await page.getByRole('button', { name: 'Histold', exact: true }).click();
      await page.locator('.office-panel').screenshot({ path: output + '/office-upgraded-mobile.png' });
      const tag = await page.locator('[data-bot="histold"]').boundingBox(); assert.ok(tag.height >= 44);
    }
  }
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.locator('[data-bot="jarvis"]').click();
  await page.waitForFunction(() => document.querySelector('canvas').dataset.zoom === '1.650');
  // The pixels must remain identical at rest with reduced motion enabled (not just CSS animations).
  await page.waitForTimeout(250);
  const still1 = await page.locator('canvas').evaluate(c => c.toDataURL());
  await page.waitForTimeout(350);
  const still2 = await page.locator('canvas').evaluate(c => c.toDataURL());
  assert.equal(still1, still2, 'Reduced motion canvas is still animating');
  await page.waitForFunction(() => document.querySelector('canvas').dataset.zoom === '1.000', null, { timeout: 14000 });
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ result: 'passed', viewports: [375,768,1024,1440], palettes, checks: ['sprite loading and palettes', 'directional stride frames', 'indoor corridor floor', 'cleaning rover patrol', 'camera follow', 'Escape reset', 'sprite hit detection', 'real Ops alarm', 'real spike celebration', 'poll dedupe', 'alarm clears', 'responsive layouts', '44px targets', 'reduced-motion static canvas', 'timed camera return', 'no browser errors'], screenshots: output }, null, 2));
  await browser.close(); server.kill();
})().catch(async error => { console.error(error); await browser?.close(); server?.kill(); process.exitCode = 1; });
