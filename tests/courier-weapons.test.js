import test from 'node:test';
import assert from 'node:assert/strict';
import '../fangames/engine.js';

const E = globalThis.CourierEngine;
const W = globalThis.CourierWeapons;
const signatures = Object.values(W.primaries);
const step = 1 / 120;

// Isolate the new weapons from star bullets and enemy AI. No position is
// substituted in campaign tests, which exercise the same code via E.update.
const api = {
  rank: (s, key) => s.upgrades.filter(id => id === key).length,
  damage(s, e, amount, id) {
    assert.ok(e.hp > 0 && e.spawnTime <= 0, 'inactive target');
    assert.ok(Number.isFinite(amount) && amount > 0);
    e.hp -= amount;
    s.contributions[id] = (s.contributions[id] || 0) + amount;
  }
};
function fixture(member, support = null, level = 1) {
  const s = E.create(member, 42);
  Object.assign(s, {x:1300, y:990, enemies:[], support, weaponLevel:level, supportLevel:support ? level : 0});
  W.reset(s);
  return s;
}
function add(s, dx, dy = 0) {
  const e = {x:s.x + dx, y:s.y + dy, radius:18, hp:10000,
    spawnTime:0, stunTime:0, id:++s._id};
  s.enemies.push(e);
  return e;
}
function advance(s, seconds, move) {
  const kinds = new Set();
  for (let index = 0; index < Math.round(seconds * 120); index++) {
    move?.(index);
    s.stageElapsed += step;
    W.tick(s, step, api);
    for (const fx of s.weaponFX) {
      kinds.add(fx.kind);
      assert.ok([fx.x, fx.y, fx.life, fx.duration, fx.radius].every(Number.isFinite));
      assert.ok(fx.life > 0 && fx.duration > 0 && fx.radius > 0);
    }
  }
  return kinds;
}

test('all fourteen weapons have a working card, unique recipe and 5 ranks', () => {
  assert.equal(signatures.length, 6);
  assert.equal(W.supports.length, 8);
  const all = [...signatures, ...W.supports];
  assert.equal(new Set(all.map(w => w.id)).size, all.length);
  for (const item of all) {
    assert.ok(E.UPGRADES.some(o => o.id === item.id));
    assert.ok(E.UPGRADES.some(o => o.id === item.requires));
    for (let rank = 1; rank <= 4; rank++) assert.ok(W.upgradeText(item.id, rank));
    assert.equal(W.upgradeText(item.id, 5), '');
    const s = E.create(W.primaries[item.id] ? item.id : 'ine', 3);
    for (const key of [item.id, item.requires, item.id]) {
      s.mode = 'upgrade'; s.draft = [key]; s.deliveries++;
      assert.equal(E.chooseUpgrade(s, key), true);
    }
    const found = s.evolutions.filter(e => e.id === item.id);
    assert.equal(found.length, 1);
    assert.equal(found[0].name, item.evolvedName);
    assert.equal(s.member === item.id ? s.weaponLevel : s.supportLevel, s.member === item.id ? 3 : 2);
  }
});

test('all companion types grow stronger at rank 5 and reset pending damage between stops', () => {
  for (const {id} of W.supports) {
    const totals = [];
    for (const level of [1, 5]) {
      const s = fixture('ine', id, level);
      add(s, 65);
      advance(s, 5);
      totals.push(s.contributions[id]);
      s.evolutions = [{id}];
      advance(s, 3);
      assert.ok(s.contributions[id] > totals.at(-1), id);
      W.reset(s);
      assert.deepEqual(s.weaponFX, []);
      assert.deepEqual(s._weapons.zones, []);
    }
    assert.ok(totals[1] > totals[0] && totals[0] > 0, id);
  }
});

test('orbit stamps follow their visible paths and a surge adds a second pair', () => {
  const s = fixture('ine');
  const near = add(s, 132), far = add(s, 192);
  advance(s, 1);
  assert.ok(near.hp < 10000);
  assert.equal(far.hp, 10000);
  s.surgeTime = 3;
  advance(s, 1);
  assert.ok(far.hp < 10000);
  assert.equal(s.weaponFX.filter(f => f.kind === 'stamp').length, 4);
  s.evolutions.push({id:'ine'});
  s.dir = {x:1,y:0};
  W.onAction(s, 'pickup', api);
  advance(s, .32);
  assert.ok(s.weaponFX.find(f => f.kind === 'ring').x > s.x + 80);
  advance(s, .4);
  assert.equal(s.weaponFX.find(f => f.kind === 'ring').x, s.x);
});

test('slow time banks clock marks and releases a burst when the skill ends', () => {
  const s = fixture('jing');
  const target = add(s, 80);
  s.slowTime = 5;
  const kinds = advance(s, 2);
  assert.ok(kinds.has('clock') && !kinds.has('burst'));
  const hp = target.hp;
  s.slowTime = 0;
  assert.ok(advance(s, step).has('burst'));
  assert.ok(hp - target.hp >= 12);
});

test('an ink trail is consumed by a special dash and deals one hit per overlapping enemy', () => {
  const s = fixture('lilpa');
  advance(s, 1, () => { s.x += 2; });
  const e = add(s, -110);
  s.dashCooldown = 2;
  s.surgeTime = 3;
  W.onAction(s, 'surge', api);
  assert.equal(s.dashCooldown, 0);
  W.onAction(s, 'dash', api);
  assert.equal(e.hp, 10000 - 25);
  W.onAction(s, 'dash', api);
  assert.equal(e.hp, 10000 - 25);
  assert.equal(s._weapons.trail.length, 0);
});

test('running charges a spark against a boss outside the trail, standing still does not', () => {
  const s = fixture('lilpa');
  s.boss = {id:200, x:s.x + 190, y:s.y + 185, hp:500, radius:35, spawnTime:0};
  add(s, 190, 80);
  advance(s, 1.5);
  assert.equal(s.boss.hp, 500);
  const kinds = advance(s, 1, () => { s.x += 2; });
  assert.ok(kinds.has('star'));
  assert.equal(s.boss.hp, 490);
});

test('return letters rebound across separated enemies and split during the evolved magnet', () => {
  const s = fixture('jururu');
  const a = add(s, 80), b = add(s, 254);
  assert.ok(advance(s, .8).has('heart'));
  assert.ok(a.hp < 10000 && b.hp < 10000);
  s.evolutions = [{id:'jururu'}];
  s.surgeTime = s.magnetTime = 3;
  const prior = s._weapons.hearts.length;
  W.onAction(s, 'pickup', api);
  assert.equal(s._weapons.hearts.length, prior + 2);
});

test('cloud impacts push a pack but leave a telegraphed charge in place', () => {
  const s = fixture('gosegu');
  const a = add(s, 65), b = add(s, 160);
  advance(s, .8);
  assert.ok(a.x > s.x + 95);
  assert.ok(b.hp < 10000);
  const t = fixture('gosegu');
  const charger = add(t, 65);
  t.hazards = [{source:charger.id, charge:true}];
  advance(t, .8);
  assert.equal(charger.x, t.x + 65);
});

test('a healing cast grows flowers, and only evolved vines hit between distant beds', () => {
  const s = fixture('viichan');
  add(s, 320);
  advance(s, .5);
  const between = add(s, 160);
  W.onAction(s, 'skill', api);
  advance(s, .1);
  assert.equal(between.hp, 10000);
  s.evolutions = [{id:'viichan'}];
  assert.ok(advance(s, .48).has('link'));
  assert.ok(between.hp < 10000);
});

test('all primary and support pairings ignore enemies in arrival protection', () => {
  for (const primary of signatures) {
    for (const support of W.supports) {
      const s = fixture(primary.id, support.id, 5);
      s.evolutions = [primary, support];
      s.surgeTime = 3;
      add(s, 105).spawnTime = 4;
      add(s, 132).spawnTime = 4;
      advance(s, 2);
      assert.deepEqual(s.contributions, {});
    }
  }
});
