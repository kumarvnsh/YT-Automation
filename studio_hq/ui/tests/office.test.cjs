const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');

function load(name) {
  const filename = path.resolve(__dirname, '../src', name + '.ts');
  const code = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const mod = new Module(filename, module); mod.filename = filename; mod.paths = module.paths;
  const nativeRequire = mod.require.bind(mod);
  mod.require = name => name.startsWith('./') && fs.existsSync(path.resolve(path.dirname(filename), name + '.ts')) ? load(name.slice(2)) : nativeRequire(name);
  mod._compile(code, filename);
  return mod.exports;
}
const { cameraTarget, easeCamera, overview, project, unproject, officeMoments } = load('OfficeEffects');
const { officeRoute, walkable } = load('OfficeNavigation');
const { createRover, stepRover, commonFootprints } = load('OfficeCommonLayout');

test('the cleaning rover patrols clear indoor lanes, docks, yields, and respects reduced motion', () => {
  const rover = createRover();
  let docked = false, traveled = false;
  for (let i = 0; i < 800; i++) {
    stepRover(rover, .1, [], false);
    assert.ok(walkable(rover.pos), 'Rover crossed indoor furniture');
    assert.ok(rover.pos.y >= 316 && rover.pos.y <= 324);
    if (rover.pos.x > 900) traveled = true;
    if (rover.state === 'charging') docked = true;
  }
  assert.ok(traveled && docked, 'Rover should clean the full corridor and return to its dock');
  const paused = createRover(), before = { ...paused.pos };
  stepRover(paused, 1, [], true); assert.deepEqual(paused.pos, before);
  stepRover(paused, .1, [{ x: 48, y: 316 }], false);
  assert.deepEqual(paused.pos, before); assert.equal(paused.state, 'waiting');
  for (const box of commonFootprints) assert.equal(walkable({ x: box.x + box.w / 2, y: box.y + box.h / 2 }), false);
});

test('camera follows edge bots without exposing space outside the office, and returns to overview', () => {
  let camera = { ...overview };
  for (const point of [{ x: 20, y: 100 }, { x: 935, y: 584 }, { x: 66, y: 414 }]) {
    for (let i = 0; i < 150; i++) {
      camera = easeCamera(camera, cameraTarget(point), 1 / 30, false);
      assert.ok(camera.x - 480 / camera.zoom >= -1e-6);
      assert.ok(camera.x + 480 / camera.zoom <= 960 + 1e-6);
      assert.ok(camera.y - 300 / camera.zoom >= -1e-6);
      assert.ok(camera.y + 300 / camera.zoom <= 600 + 1e-6);
    }
    const screen = project(point, camera), original = unproject(screen, camera);
    assert.ok(Math.hypot(point.x - original.x, point.y - original.y) < 1e-6);
  }
  for (let i = 0; i < 150; i++) camera = easeCamera(camera, overview, 1 / 30, false);
  assert.ok(Math.abs(camera.zoom - 1) < 1e-6);
  assert.deepEqual(easeCamera(camera, cameraTarget({ x: 66, y: 132 }), .01, true), cameraTarget({ x: 66, y: 132 }));
});

test('celebrations require fresh, connected, measured same-age outperformance', () => {
  const now = Date.parse('2026-12-06T12:00:00Z');
  const video = { id: 'video', title: 'A breakout', published: '2026-12-05', views: 240, typical: 100, ratio: 2.4 };
  const data = { status: 'connected', checked_at: new Date(now).toISOString(), breakouts: [video] };
  assert.equal(officeMoments({ histold: data }, now).length, 1);
  for (const patch of [{ status: 'error' }, { checked_at: '2026-12-01T00:00:00Z' }, { checked_at: null }])
    assert.equal(officeMoments({ histold: { ...data, ...patch } }, now).length, 0);
  for (const patch of [{ ratio: .2 }, { ratio: Infinity }, { typical: 0 }, { views: 20 }])
    assert.equal(officeMoments({ histold: { ...data, breakouts: [{ ...video, ...patch }] } }, now).length, 0);
  const first = officeMoments({ histold: data }, now)[0].id;
  assert.equal(officeMoments({ histold: { ...data, breakouts: [{ ...video, ratio: 3 }] } }, now)[0].id, first);
  assert.deepEqual(officeMoments(undefined, now), []);
});

test('all workstations can reach each other, the studio, and every break spot without crossing furniture', () => {
  const points = [{ x: 462, y: 154 }, { x: 66, y: 132 }, { x: 698, y: 132 }, { x: 66, y: 414 }, { x: 698, y: 408 },
    { x: 512, y: 486 }, { x: 706, y: 584 }, { x: 300, y: 320 }, { x: 852, y: 552 }, { x: 600, y: 324 },
    { x: 760, y: 584 }, { x: 902, y: 586 }, { x: 150, y: 320 }, { x: 930, y: 518 }, { x: 812, y: 588 }, { x: 420, y: 326 }];
  for (const from of points.slice(0, 5)) for (const to of points) {
    const route = officeRoute(from, to);
    assert.ok(route.length, `No route from ${JSON.stringify(from)} to ${JSON.stringify(to)}`);
    assert.deepEqual(route.at(-1), to);
    for (let i = 1; i < route.length; i++) {
      const a = route[i - 1], b = route[i], distance = Math.hypot(a.x - b.x, a.y - b.y);
      for (let step = 0; step <= distance; step += 2) {
        const ratio = distance ? step / distance : 0;
        assert.ok(walkable({ x: a.x + (b.x - a.x) * ratio, y: a.y + (b.y - a.y) * ratio }), `Route crosses an obstacle: ${JSON.stringify({ a, b })}`);
      }
    }
  }
});

test('shipping atlases have sixteen cells: 32px characters/tiles and 64px room props', () => {
  for (const id of ['jarvis', 'histold', 'shotsnip', 'debugandchill', 'operations', 'tiles',
    'strategy-props', 'studio-props', 'operations-props', 'histold-props', 'shotsnip-props', 'debugandchill-props', 'common-props']) {
    const png = fs.readFileSync(path.resolve(__dirname, '../public/office', id + '.png'));
    assert.equal(png.subarray(1, 4).toString(), 'PNG');
    const size = id.endsWith('-props') ? 256 : 128;
    assert.equal(png.readUInt32BE(16), size); assert.equal(png.readUInt32BE(20), size);
  }
});
