import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createGame, dispatch, restore, serialize, SAVE_KEY, LEGACY_SAVE_KEY} from '../rpg/engine.js';
import {ticketSeat, renderTicket} from '../rpg/ticket.js';
import {combatPlan} from './rpg-combat-plan.js';

test('V1 battle resumes on a new board without inventing earlier choices', () => {
  const raw = readFileSync(new URL('./fixtures/ipari-v1-battle.json',import.meta.url),'utf8');
  const v1 = JSON.parse(raw);
  let state = restore(raw);
  assert.equal(LEGACY_SAVE_KEY, 'isegye:rpg:v1');
  assert.equal(SAVE_KEY, 'isegye:rpg:v2');
  assert.equal(state.version,2);
  for(const prop of ['position','player','solved','met','checkpoint','stats']) assert.deepEqual(state[prop],v1[prop]);
  for(const prop of ['hp','phase','turn','id']) assert.equal(state.battle[prop],v1.battle[prop]);
  assert.equal(state.routes[0],null);
  assert.match(renderTicket(state,String),/기록 없음/);
  assert.deepEqual(state.party,['jingburger']);
  for(let i=0; i<70 && state.mode==='battle';i++) {
    state=dispatch(state,combatPlan(state));
    assert.deepEqual(restore(serialize(state)),state);
  }
  assert.equal(state.mode,'explore');
  assert.ok(state.defeated.includes(v1.battle.id));
});

test('no invalid party, route, guest or mission can be imported',()=>{
  for (const patch of [
    {party:['ine']},{talent:'guard'},{routes:[0]},{routes:[null,null,null,1,null,null]},
    {quest:{note:false,reply:1,guest:false}},{quest:{note:true,reply:null,guest:true}},
    {bypassed:['first-light-guardian']},{highlights:['jingburger']}
  ]) assert.equal(restore(JSON.stringify({...createGame(),...patch})),null);
});

test('a seat is only assigned at the ending and depends on all six choices',()=>{
  const state=createGame(), seats=new Set();
  assert.equal(ticketSeat(state),'미지정');
  state.mode='ending';
  assert.equal(ticketSeat(state),'첫 공연 초대석');
  for(let i=0;i<64;i++) {
    state.routes=i.toString(2).padStart(6,'0').split('').map(Number);
    seats.add(ticketSeat(state));
  }
  assert.equal(seats.size,64);
});

test('a bench swap cannot change an encounter already in progress',()=>{
  const state=restore(readFileSync(new URL('./fixtures/ipari-v1-battle.json',import.meta.url),'utf8'));
  const original=structuredClone(state);
  const swapped=dispatch(state,{type:'party',members:['ine'],talent:'relay'});
  assert.deepEqual(swapped,original);
  assert.deepEqual(state,original);
});
