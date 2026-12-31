// Optional balance diagnostic. This measures simulated inputs, not human win rates.
import {steerCourier} from '../tests/courier-driver.mjs';

const E = globalThis.CourierEngine;
const strategies = {
  first: s => s.draft[0],
  second: s => s.draft[1],
  unowned: s => s.draft.find(id => !s.upgrades.includes(id)) ?? s.draft[0],
  recovery: s => s.hearts <= 2 && s.draft.includes('shield') ? 'shield' : s.draft[0]
};

function simulate(member, seed, choose) {
  const s = E.create(member, seed, 'normal');
  const stages = E.ROUTES.map(() => ({frames:0, empty:0, patterns:0, afterBoss:0}));
  const inRange = e => e.spawnTime<=0 && Math.hypot(e.x-s.x,e.y-s.y)<360;
  while (s.mode==='playing' || s.mode==='upgrade') {
    if (s.mode==='upgrade') {
      if (!E.chooseUpgrade(s,choose(s))) throw new Error('Unavailable upgrade');
      continue;
    }
    const current = stages[s.stage];
    current.frames++;
    if (!s.enemies.some(inRange) && !(s.boss && inRange(s.boss))) current.empty++;
    if (s.boss) current.patterns=Math.max(current.patterns,s.boss.pattern);
    if (s.bossDefeated && s.cargo<s.required) current.afterBoss++;
    steerCourier(s);
    s.events.length=0;
  }
  return {member, seed, stages, won:s.mode==='won', seconds:s.elapsed, build:s.upgrades.toSorted().join('/'), kills:s.stats.kills};
}

for (const [strategy,choose] of Object.entries(strategies)) {
  const runs = E.MEMBER_LIST.flatMap(m => Array.from({length:8}, (_,i)=>simulate(m.id,770+i,choose)));
  const wins = runs.filter(r=>r.won);
  const average = fn => wins.length ? Number((wins.reduce((sum,r)=>sum+fn(r),0)/wins.length).toFixed(2)) : null;
  console.log(JSON.stringify({
    strategy, runs:runs.length, wins:wins.length, builds:new Set(wins.map(r=>r.build)).size,
    seconds:average(r=>r.seconds), kills:average(r=>r.kills),
    emptyPercent:E.ROUTES.map((_,i)=>average(r=>100*r.stages[i].empty/r.stages[i].frames)),
    finalPatterns:average(r=>r.stages.at(-1).patterns),
    finalCollectionSeconds:average(r=>r.stages.at(-1).afterBoss/30)
  }));
}
