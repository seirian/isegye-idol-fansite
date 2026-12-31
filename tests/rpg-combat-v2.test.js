import test from 'node:test';
import assert from 'node:assert/strict';
import { CHAPTERS, FINALE } from '../rpg/content.js';
import { createGame, currentScene, dispatch, restore, serialize } from '../rpg/engine.js';
import { startCombat, combatDevices, combatIntent, combatPreview, combatSupports, combatObjective } from '../rpg/combat.js';
import { tacticalRange, tacticalApproach, tacticalTerrain, tacticalMoves, tacticalActive, tacticalSites } from '../rpg/tactics.js';
import { combatPlan } from './rpg-combat-plan.js';

const tactic=(command,id)=>({type:'tactic',command,id});
const move=move=>({type:'battle',move});
const skill=id=>({type:'support',id});

// Fixtures stand at a real checkpoint with the weakest attack growth. Only
// the initial fixture is constructed. Every decision after it goes through
// dispatch, including changes of stage, rescue, defeat and retry.
function open(chapter,boss=true,route=1,party=null,talent='guard',help=false,phase=0) {
  const state=createGame(), previous=CHAPTERS.slice(0,chapter);
  const here=CHAPTERS[chapter], encounter=here ? here.encounters[Number(boss)] : FINALE.encounter;
  state.chapter=chapter; state.room=here ? (boss ? 2 : 1) : 0;
  state.met=CHAPTERS.slice(0,chapter+1).map(c=>c.member);
  state.party=party || state.met.slice(0,2);
  state.talent=chapter ? talent : null;
  state.upgrades=Array(Math.floor((chapter+1)/2)).fill('bond');
  state.routes=CHAPTERS.map(c=>c.index<=chapter ? route : null);
  state.help=help; state.finalMet=chapter===6;
  state.defeated=previous.flatMap(c=>c.encounters.map(e=>e.id));
  state.solved=previous.map(c=>c.id);
  if (here && boss) { state.defeated.push(here.encounters[0].id); state.solved.push(here.id); }
  state.stats.battles=state.defeated.length;
  state.player={hp:100+10*chapter,maxHp:100+10*chapter,level:chapter+1,attack:12+2*chapter,focus:6};
  const scene=currentScene(state);
  const obj=scene.objects.find(o=>o.id===(!here?'final-boss':boss?'boss':'guardian'));
  state.position=[[1,0],[-1,0],[0,1],[0,-1]].map(([dx,dy])=>({x:obj.x+dx,y:obj.y+dy})).find(p=>scene.tiles[p.y]?.[p.x]==='.');
  startCombat(state,encounter,phase);
  return state;
}
function finish(state,checkSaves=false) {
  for (let step=0;step<60 && state.mode==='battle';step++) {
    const next=dispatch(state,combatPlan(state));
    if (checkSaves) assert.deepEqual(restore(serialize(next)),next,combatObjective(state));
    state=next;
  }
  assert.equal(state.mode,state.chapter===6 ? 'ending' : 'explore',state.battle?.id+' '+state.party.join('/')+' '+combatObjective(state));
  return state;
}

test('every ordered party on both routes and both difficulties can solve each stage with either talent',()=>{
  const maps=new Set();
  let cases=0;
  for (let chapter=0; chapter<=6; chapter++) {
    const allies=CHAPTERS.slice(0,chapter+1).map(c=>c.member);
    const parties=allies.length===1 ? [allies] : allies.flatMap(a=>allies.filter(b=>a!==b).map(b=>[a,b]));
    for (const boss of chapter===6 ? [true] : [true,false]) for (const route of [0,1]) {
      for (const party of parties) for (const talent of ['guard','relay']) for (const help of [false,true]) {
        const state=open(chapter,boss,route,party,talent,help);
        for (const ally of state.battle.field.allies) {
          const selected=dispatch(state,tactic('select',ally.id));
          assert.ok(tacticalApproach(selected,tacticalRange(ally)),'opening basic attack '+ally.id);
          if (ally.id!=='hero') assert.ok(combatSupports(selected).find(s=>s.id===ally.id)?.available);
        }
        finish(state,party===parties[0] && !help && talent==='guard');
        cases++;
      }
      for (const phase of chapter===6 ? [0,1,2] : [0]) {
        const state=open(chapter,boss,route,null,null,false,phase);
        for (const p of tacticalSites(state)) assert.notEqual(tacticalTerrain(state,p.x,p.y),'#');
        maps.add(Array.from({length:42},(_,i)=>tacticalTerrain(state,i%7,Math.floor(i/7))).join(''));
      }
    }
  }
  assert.equal(maps.size,15);
  assert.equal(cases,1376);
});

test('no encounter or finale phase can be won by damage alone, even with a depleted leader',()=>{
  for (let chapter=0; chapter<=6; chapter++) for (const boss of chapter===6 ? [true] : [true,false]) {
    for (const phase of chapter===6 ? [0,1,2] : [0]) {
      let state=open(chapter,boss,1,null,'guard',true,phase);
      state.battle.hp=2;
      for (let i=0;i<8;i++) state=dispatch(state,move('attack'));
      assert.equal(state.mode,'battle');
      assert.equal(state.battle.phase,phase);
      assert.equal(state.battle.hp,1);
    }
  }
});

test('hero first keeps all companion actions, previews equal resolved hits and a voluntary end skips the rest',()=>{
  const s=open(2);
  const before=combatPreview(s);
  let next=dispatch(s,move('attack'));
  assert.equal(s.battle.hp-next.battle.hp,before.attack);
  assert.equal(next.battle.turn,0);
  assert.equal(next.battle.field.active,'jingburger');
  assert.deepEqual(next.battle.field.acted,['hero']);
  assert.deepEqual(dispatch(next,tactic('select','hero')),next);
  for (const p of tacticalMoves(next)) {
    const preview=combatPreview(next,p), moved=dispatch(next,{type:'tactic',command:'move',x:p.x,y:p.y});
    assert.equal(combatIntent(moved).damage,preview.damage);
    assert.equal(dispatch(moved,move('end')).player.hp,preview.hp);
    if (preview.attack!==null) assert.equal(moved.battle.hp-dispatch(moved,move('attack')).battle.hp,preview.attack);
  }
  next=dispatch(next,move('end'));
  assert.equal(next.battle.turn,1);
  assert.deepEqual(next.battle.field.acted,[]);
  assert.equal(next.battle.field.active,'hero');
});

test('microphone and bell alter deployment and the threatened lamp can be saved in two ways',()=>{
  const mic=open(0,true,0), bell=open(0,true,1);
  assert.equal(mic.battle.exposed,2);
  assert.notDeepEqual(tacticalActive(mic),tacticalActive(bell));
  assert.ok(!combatDevices(mic).some(d=>d.id==='bell'));
  const threatened=combatDevices(mic).find(d=>d.threatened);
  const lost=dispatch(mic,move('end'));
  assert.equal(lost.battle.field.lit.length,0);
  const guarded=dispatch(dispatch(mic,tactic('approach',threatened.id)),move('end'));
  assert.deepEqual(guarded.battle.field.lit,[0]);
  const saved=dispatch(bell,tactic('use','bell'));
  assert.equal(combatIntent(saved).damage,0);
  assert.equal(combatDevices(saved).find(d=>d.id==='bell').ready,false);
  assert.ok(dispatch(saved,move('end')).battle.field.lit.includes(0));
  assert.equal(finish(saved).mode,'explore');
});

test('only the active companion can use their skill and reserves share one call across the whole encounter',()=>{
  let s=open(6,true,0,['jingburger','ine']);
  assert.deepEqual(dispatch(s,skill('jingburger')),s);
  s=dispatch(s,skill('gosegu'));
  assert.equal(s.battle.field.silence,true);
  assert.equal(s.battle.field.guest,true);
  assert.deepEqual(s.finalContributions,['gosegu']);
  assert.deepEqual(dispatch(s,skill('jururu')),s);
  s=dispatch(s,skill('jingburger'));
  assert.equal(s.battle.exposed,2);
  assert.equal(tacticalActive(s).id,'ine');
  s.player.hp=70;
  assert.ok(dispatch(s,skill('ine')).player.hp>70);
  for(let i=0;s.mode==='battle' && i<50;i++) {
    assert.equal(s.battle.field.guest,true);
    s=dispatch(s,combatPlan(s));
  }
  assert.equal(s.mode,'ending');
  assert.deepEqual(new Set(s.finalContributions),new Set(['gosegu','jingburger','ine']));
});

test('relay extends one movement and the third-chapter upgrade adds a second square',()=>{
  for(const chapter of [1,3]) {
    const state=open(chapter,true,0,null,'relay');
    let next=dispatch(state,move('cheer'));
    assert.equal(next.battle.field.relay,true);
    assert.equal(Math.max(...tacticalMoves(next).map(m=>m.cost)),chapter===1?4:5);
    next=dispatch(next,move('defend'));
    assert.equal(next.battle.field.relay,false);
  }
});

test('the carrier, protection talent and recovery are reflected in the projected health',()=>{
  const seed=open(1,true,0);
  const stage=dispatch(dispatch(seed,move('cheer')),move('cheer'));
  const advertised=combatIntent(stage).damage;
  // The last actor must get the same warning even when carrying a seed
  // changes the next turn. Walk up before confirming to include cover.
  const pickup=dispatch(stage,tactic('approach','site-0'));
  assert.ok(advertised>0);
  const forecast=combatPreview(pickup);
  const carried=dispatch(pickup,tactic('use','site-0'));
  assert.equal(carried.battle.field.carrier,'ine');
  assert.equal(carried.player.hp,forecast.hp);
  assert.equal(combatDevices(carried)[1].ready,false);
  assert.equal(combatDevices(carried)[1].approach,false);
  for (const help of [false,true]) {
    const guard=open(6,true,1,null,'guard',help);
    guard.player.hp=75;
    // The first companion starts on C3, so move them aside first.
    const ally=dispatch(guard,tactic('select','jingburger'));
    const moved=dispatch(ally,{type:'tactic',command:'move',x:3,y:2});
    const hero=dispatch(moved,tactic('select','hero'));
    const protectedParty=dispatch(hero,{type:'tactic',command:'move',x:2,y:2});
    const expected=combatPreview(protectedParty);
    const next=dispatch(protectedParty,move('end'));
    assert.equal(next.player.hp,expected.hp);
    assert.equal(next.player.hp,75-expected.damage+8+(help?5:0));
    assert.ok(next.battle.field.lit.includes(0));
  }
});

test('the route to a device matches its preview and leaves an action for activation',()=>{
  const base=open(0,true,0);
  const paths=combatDevices(base).filter(d=>d.approach);
  assert.ok(paths.length);
  for (const d of paths) {
    const moved=dispatch(base,tactic('approach',d.id));
    assert.deepEqual(tacticalActive(moved),{id:'hero',...d.approachPoint});
    assert.deepEqual(moved.battle.field.acted,[]);
    assert.equal(moved.battle.turn,base.battle.turn);
    assert.equal(combatPreview(base,d.approachPoint).damage,combatIntent(moved).damage);
  }
});

test('lineup matters on the cat route and help removes the extra counter phase',()=>{
  const close=finish(open(5,true,0,['jingburger','ine'],'relay'));
  const remote=finish(open(5,true,0,['viichan','gosegu'],'relay'));
  assert.ok(remote.stats.turns<close.stats.turns);
  const easy=finish(open(4,true,1,null,'guard',true));
  const normal=finish(open(4,true,1,null,'guard',false));
  assert.ok(easy.stats.turns<normal.stats.turns);
});

test('all three retry points survive a loss and save restoration',()=>{
  for (const phase of [0,1,2]) {
    let s=open(6,true,0,null,'guard',false,phase);
    s.player.hp=1;
    s=dispatch(s,move('end'));
    assert.equal(s.mode,'defeat');
    s=dispatch(restore(serialize(s)),{type:'retry'});
    assert.equal(s.battle.phase,phase);
    assert.equal(s.checkpoint.phase,phase);
    assert.equal(s.battle.turn,0);
    finish(s,true);
  }
});
test('reject corrupted site, deployment and action state',()=>{
  const state=open(1);
  for (const field of [{lit:[0,0]},{lit:[90]},{lit:[0],carrier:'gosegu'},{boarded:['hero']},{stage:9},{cooldown:7},
      {bell:true},{guest:'yes'},{strike:-1},{acted:['hero']},{active:'leader'},{moved:['hero','hero']}]) {
    const corrupted=structuredClone(state);
    Object.assign(corrupted.battle.field,field);
    assert.equal(restore(JSON.stringify(corrupted)),null);
  }
});
