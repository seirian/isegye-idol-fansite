// The field has seven columns and six ranks. Coordinates refer to the foot of
// each figure, both here and in the isometric renderer.
export const TACTIC_COLS = 7;
export const TACTIC_ROWS = 6;
// Each rehearsal, main stage and encore phase has its own board. Sites are
// traversable. Keep the central lanes clear so every ally opens with a shot.
const tacticMaps = [
  ['#..+..#', '..#...+', '.+.....', '...+...', '.+..#..', '+...+.#'],
  ['#.+...#', '...+..#', '.+....+', '...+...', '#...+..', '.+#..+.'],
  ['#..#.+.', '.+....#', '#..+...', '...+..#', '.+....+', '.#..#..'],
  ['+..#...', '..+...+', '#..+...', '....+..', '#..+..+', '..+#...'],
  ['..#..+#', '..+.#..', '.+....#', '...+...', '#...+..', '..#..+.'],
  ['#.+.#..', '.#....+', '...+...', '...+...', '.#..+.#', '+...#..'],
  ['#..#..+', '....+..', '.+....#', '...+...', '..+....', '#..#..+'],
  ['#.#...+', '....+..', '.#....+', '...+...', '.#....+', '#.#...+'],
  ['..+.#..', '.+..#..', '#...+..', '...+..#', '....+..', '#..#.+.'],
  ['#..#..+', '...+..#', '.+....#', '...+...', '.+....#', '#..#..+'],
  ['.+...+#', '..+#...', '....+..', '#..+..#', '....+..', '..+#...'],
  ['#..+..#', '.+....+', '.#.....', '...+..#', '.#....+', '#..+..#'],
  ['.#..+.#', '..+....', '#...+..', '.+.....', '#...+..', '..+...#'],
  ['+..#..+', '.+....#', '....+..', '...+...', '....+..', '+..#..+'],
  ['#..+..#', '.#....+', '+...+..', '...+...', '+...+..', '.#...+#']
];
export function tacticalBoard(state) {
  return state.chapter === 6 ? 12 + (state.battle.phase || 0) : state.chapter * 2 + Number(state.battle.boss);
}
export function tacticalSites(state) {
  const far = state.routes?.[state.chapter] === 1;
  const y = far ? 5 : 0;
  return [
    [[3,1],[3,4]], [[1,2],[3,1],[5,4]],
    [[1,1],[5,4]], [[1,3],[5,y]],
    [[1,1],[4,2],[5,5]], [[2,0],[3,5]],
    [[3,2],[6,4]], [[1,3],[6,y]],
    [[1,1],[5,5]], [[1,1],[3,far ? 4 : 2],[5,5]],
    [[1,0],[4,5]], [[1,3],[3,y],[6,far ? 4 : 1]],
    [[2,1],[4,4],[1,3]], [[1,1],[4,3],[2,5]], [[2,1],[4,4]]
  ][tacticalBoard(state)].map(([x,y]) => ({x,y}));
}
const tacticSteps = [[-1,0],[0,-1],[1,0],[0,1]];
const tacticDistance = (a, b) => Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
const tacticMatch = (a, b) => a.x === b.x && a.y === b.y;
const tacticKey = p => p.y * TACTIC_COLS + p.x;

export function tacticalTerrain(state, x, y) {
  return tacticMaps[tacticalBoard(state)]?.[y]?.[x] ?? '#';
}

function tacticSquad(state) {
  const members = state.party?.length ? state.party : state.met.slice(-2);
  return ['hero', ...members];
}

export function createTacticalField(state) {
  const members = tacticSquad(state);
  const board = tacticalBoard(state), route = state.routes?.[state.chapter];
  const x = board === 1 && route === 0 ? 3 : 2;
  const positions = board === 9 && route === 1 ? [[2,4],[2,3],[2,2]] : [[x,3],[x,2],[x,4]];
  const unit = (id, x, y) => ({ id, x, y });
  const lit = board === 1 || board === 12 ? [0] : board === 5 && (route === 0 || route === 1) ? [route] : [];
  return {
    allies:members.map((id, i) => unit(id, ...positions[i])),
    leader:unit('leader', 5,3),
    echo:state.battle.boss ? { ...unit('echo', board===7 ? 3 : 5,1), hp:tacticalEchoMax(state) } : null,
    active:'hero', target:'leader', moved:[], acted:[], guard:0, silence:false,
    lit, stage:0, strike:0, carrier:null, boarded:[], guest:false, bell:false,
    combo:false, relay:false, cooldown:0
  };
}

export function tacticalEchoMax(state) { return Math.ceil(state.battle.maxHp * .12); }

export function tacticalUnits(state) {
  const field = state.battle.field;
  return [...field.allies, field.leader, ...(field.echo?.hp > 0 ? [field.echo] : [])];
}
export function tacticalActive(state) {
  return state.battle.field.allies.find(a => a.id === state.battle.field.active);
}
export function tacticalTarget(state) {
  const field = state.battle.field;
  return field.target === 'echo' && field.echo?.hp > 0 ? field.echo : field.leader;
}
export function tacticalRange(unit) { return unit.id === 'hero' ? 1 : 2; }

// Breadth-first traversal gives actual path costs and never crosses another unit.
function tacticPaths(state, unit) {
  const blocked = new Set(tacticalUnits(state).filter(u => u.id !== unit.id).map(tacticKey));
  const origin = {x:unit.x, y:unit.y, cost:0, parent:null};
  const queue = [origin], visited = new Set([tacticKey(origin)]);
  for (let i = 0; i < queue.length; i++) {
    const cell = queue[i];
    for (const [dx,dy] of tacticSteps) {
      const p = {x:cell.x+dx, y:cell.y+dy, cost:cell.cost+1, parent:cell};
      if (tacticalTerrain(state,p.x,p.y) === '#' || blocked.has(tacticKey(p)) || visited.has(tacticKey(p))) continue;
      queue.push(p); visited.add(tacticKey(p));
    }
  }
  return queue;
}

export function tacticalMoves(state) {
  const unit = tacticalActive(state), field = state.battle.field;
  if (field.moved.includes(unit.id) || field.acted.includes(unit.id)) return [];
  return tacticPaths(state, unit).filter(p => p.cost > 0 && p.cost <= tacticBudget(state));
}

function tacticBudget(state) {
  const f = state.battle.field;
  // Switching actors after moving must not grant the same relay twice.
  const pending = f.moved.some(id=>id!=='hero' && !f.acted.includes(id));
  return 3 + (f.relay && !pending && f.active !== 'hero' ? (state.upgrades.length >= 2 ? 2 : 1) : 0);
}

// Approach an objective without spending an action. Choose a full reachable
// path first, then clip to this turn's allowance so walls never trap auto-walk.
export function tacticalStep(state, point, range = 1) {
  const unit = tacticalActive(state), budget = tacticBudget(state);
  if (state.battle.field.moved.includes(unit.id)) return null;
  let spot = tacticPaths(state,unit).find(p => tacticDistance(p,point) <= range);
  if (!spot?.cost) return null;
  while (spot.cost > budget) spot = spot.parent;
  return {x:spot.x,y:spot.y};
}

function tacticFiringPoint(state, unit, target, range, budget) {
  const spots = tacticPaths(state,unit).filter(p => p.cost <= budget && tacticDistance(p,target) <= range);
  return spots.sort((a,b) => a.cost - b.cost)[0] || null;
}

export function tacticalApproach(state, range) {
  const unit = tacticalActive(state), target = tacticalTarget(state);
  return tacticFiringPoint(state, unit, target, range, state.battle.field.moved.includes(unit.id) ? 0 : tacticBudget(state));
}

export function tacticalFlank(state) {
  const unit = tacticalActive(state), target = tacticalTarget(state);
  if (tacticDistance(unit, target) !== 1) return false;
  return state.battle.field.allies.some(a => a.id !== unit.id && a.x + unit.x === target.x * 2 && a.y + unit.y === target.y * 2);
}

export function tacticalCommand(state, action) {
  const f = state.battle.field;
  if (action.command === 'select' && f.allies.some(a => a.id === action.id) && !f.acted.includes(action.id)) {
    f.active = action.id;
  } else if (action.command === 'target' && (action.id === 'leader' || (action.id === 'echo' && f.echo?.hp > 0))) {
    f.target = action.id;
  } else if (action.command === 'move') {
    const cell = tacticalMoves(state).find(p => p.x === action.x && p.y === action.y);
    if (cell) {
      const unit = tacticalActive(state);
      unit.x = cell.x; unit.y = cell.y; f.moved.push(unit.id);
    }
  }
}

// Walk toward a reachable attack position. If allies block all adjacent tiles,
// take the shortest available approach to a different ally instead.
export function advanceTacticalEnemy(state, enemy) {
  const paths = tacticPaths(state,enemy);
  let best = null;
  for (const ally of state.battle.field.allies) {
    for (const p of paths) {
      if (tacticDistance(p,ally) === 1 && (!best || p.cost < best.spot.cost)) best = {ally,spot:p};
    }
  }
  if (!best) return null;
  let dest = best.spot;
  while (dest.cost > 2) dest = dest.parent;
  enemy.x = dest.x; enemy.y = dest.y;
  return tacticDistance(enemy, best.ally) === 1 ? best.ally : null;
}

export function restoreTacticalField(state, field) {
  if (field === undefined) return createTacticalField(state);
  const expected = createTacticalField(state);
  const validUnit = (u, id) => u && u.id === id && Number.isInteger(u.x) && Number.isInteger(u.y) && tacticalTerrain(state,u.x,u.y) !== '#';
  const squad = tacticSquad(state);
  const validList = a => Array.isArray(a) && new Set(a).size === a.length && a.every(id => squad.includes(id));
  if (!field || !Array.isArray(field.allies) || field.allies.length !== squad.length ||
      !field.allies.every((u,i) => validUnit(u,squad[i])) || !validUnit(field.leader,'leader') ||
      !validList(field.moved) || !validList(field.acted) || !validList(field.boarded) ||
      !squad.includes(field.active) || field.acted.includes(field.active) ||
      ![0,.45,.76,.85].includes(field.guard) ||
      !['silence','guest','bell','combo','relay'].every(k => typeof field[k] === 'boolean')) return null;
  const board = tacticalBoard(state), sites = tacticalSites(state);
  const validIndex = n => Number.isInteger(n) && n >= 0 && n < sites.length;
  if (!Array.isArray(field.lit) || new Set(field.lit).size !== field.lit.length || !field.lit.every(validIndex) ||
      !validIndex(field.strike) || ![0,1,2].includes(field.stage) || ![0,1,2].includes(field.cooldown) ||
      (field.carrier !== null && (board !== 3 || !squad.includes(field.carrier))) ||
      (board === 3 && field.lit.includes(0) !== Boolean(field.carrier)) ||
      (field.boarded.length && board !== 7) || (field.bell && !(state.chapter === 0 && state.routes?.[0] === 1))) return null;
  if (expected.echo ? (!validUnit(field.echo,'echo') || !Number.isInteger(field.echo.hp) || field.echo.hp < 0 || field.echo.hp > tacticalEchoMax(state)) : field.echo !== null) return null;
  if ((field.stage===2 && board!==5) ||
      (field.stage && ![0,1,5,6,9,11,12].includes(board)) ||
      (field.stage && [0,6,11].includes(board) && !field.lit.length) ||
      (field.stage && [1,12].includes(board) && field.lit.length<2) ||
      (field.stage && board===5 && (field.lit.length<2 || field.echo.hp)) ||
      (field.stage===2 && state.battle.hp>state.battle.maxHp/2) ||
      (field.boarded.length && !field.lit.includes(0))) return null;
  if (field.target !== 'leader' && !(field.target === 'echo' && field.echo?.hp > 0)) return null;
  const units = [...field.allies, field.leader, ...(field.echo?.hp > 0 ? [field.echo] : [])];
  if (new Set(units.map(tacticKey)).size !== units.length) return null;
  const coords = u => ({id:u.id, x:u.x, y:u.y});
  return {allies:field.allies.map(coords), leader:coords(field.leader), echo:field.echo && {...coords(field.echo),hp:field.echo.hp},
    active:field.active,target:field.target,moved:[...field.moved],acted:[...field.acted],guard:field.guard,silence:field.silence,
    lit:[...field.lit],stage:field.stage,strike:field.strike,carrier:field.carrier,boarded:[...field.boarded],
    guest:field.guest,bell:field.bell,combo:field.combo,relay:field.relay,cooldown:field.cooldown};
}
