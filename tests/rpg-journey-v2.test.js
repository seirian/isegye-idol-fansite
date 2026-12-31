import test from 'node:test';
import assert from 'node:assert/strict';
import { CHAPTERS, FINALE } from '../rpg/content.js';
import { createGame, currentScene, dispatch, restore, serialize } from '../rpg/engine.js';
import { fieldRoute, renderField } from '../rpg/field.js';
import { journeyEnding, journeyObjective, journeyQuest, journeyRoute } from '../rpg/journey.js';

// Start a chapter with validated prior progress. From this point use the same
// movement, interactions, choices and save checks as the browser.
function atChapter(index) {
  const s = createGame();
  s.mode = 'explore';
  s.dialogue = null;
  s.chapter = index;
  s.player.level = index + 1;
  s.upgrades = Array(Math.floor((index + 1) / 2)).fill('spark');
  s.talent = index ? 'guard' : null;
  s.player.attack += 2 * index + 3 * s.upgrades.length;
  s.player.hp = s.player.maxHp = 100 + 10 * index;
  for (const c of CHAPTERS.slice(0, index)) {
    s.met.push(c.member);
    s.solved.push(c.id);
    s.defeated.push(...c.encounters.map(e => e.id));
  }
  s.party = s.met.slice(0, 2);
  s.stats.battles = s.defeated.length;
  return restore(serialize(s));
}

function event(s, action) {
  const next = dispatch(s, action);
  return restore(serialize(next));
}

function examine(s, id) {
  assert.equal(s.mode, 'explore');
  const scene = currentScene(s), target = scene.objects.find(o => o.id === id);
  assert.ok(target, scene.id + '/' + id);
  const path = fieldRoute(scene, s.position, { ...target, adjacent: true });
  assert.ok(path);
  for (const p of path) s = event(s, { type:'move', dx:p.x-s.position.x, dy:p.y-s.position.y });
  return event(s, { type:'interact', id });
}

function finish(s, reply=0) {
  while (s.mode === 'dialogue') s = event(s, { type:'dialogueNext', reply });
  return s;
}
function choose(s, id) { return event(s, { type:'choose', id }); }
function control(s, index, id) { return choose(examine(s, 'control-' + index), id); }

test('six decisions change both the walkable path and the promise on the ticket', () => {
  for (const c of CHAPTERS) {
    const start = atChapter(c.index);
    assert.equal(journeyRoute(c.index,null), null);
    const a = finish(examine(start, 'member'),0), b = finish(examine(start, 'member'),1);
    assert.equal(a.routes[c.index],0);
    assert.equal(b.routes[c.index],1);
    for (const key of ['stamp','effect','ending']) assert.notEqual(journeyRoute(c.index,0)[key],journeyRoute(c.index,1)[key]);
    for (const room of [0,1,2]) assert.notDeepEqual(currentScene({...a,room}).tiles, currentScene({...b,room}).tiles);
    assert.notEqual(journeyObjective(a),journeyObjective(b));
    if(c.index < 5) {
      const next = atChapter(c.index + 1);
      const lines = [a,b].map(s=>examine({...next,routes:s.routes},'member').dialogue.lines);
      assert.notEqual(lines[0][1],lines[1][1]);
    }
  }
});

test('all eighteen venue plans are distinct; every former floor tile, exit, and prop stays connected', () => {
  const rooms = CHAPTERS.flatMap(c=>c.rooms);
  assert.equal(new Set(rooms.map(r=>JSON.stringify(r.objects.map(o=>[o.type,o.x,o.y])))).size,18);
  for (const index of [0,1,2,3,4,5,6]) {
    const s=atChapter(index), c=CHAPTERS[index];
    for (const [room,base] of (c?.rooms || [FINALE.room]).entries()) {
      for(const route of [null,0,1]) for(const complete of [false,true]) {
        s.room=room;
        s.routes.fill(route);
        s.quest={note:complete,reply:complete&&index>=2?0:null,guest:complete&&index>=4};
        if(c) {
          s.solved=s.solved.filter(id=>id!==c.id);
          s.defeated=s.defeated.filter(id=>!c.encounters.some(e=>e.id===id));
          const p=s.puzzle[c.id];
          p.layer=complete?'story':'real';
          p.wings=[complete,true,complete];
          p.values=complete?c.puzzle.solution:[null,null,null];
          if(complete) {
            s.solved.push(c.id);
            s.defeated.push(...c.encounters.map(e=>e.id));
          }
        }
        const scene=currentScene(s);
        const positions=scene.objects.map(o=>[o.x,o.y].join(','));
        assert.equal(new Set(positions).size,positions.length,scene.id);
        assert.ok(renderField(scene,s,()=>'<span></span>').includes('field-board'));
        for(const o of scene.objects)assert.equal(scene.tiles[o.y][o.x],'.',scene.id+'/'+o.id);
        for(let y=1;y<=7;y++)for(let x=1;x<=13;x++) {
          if(base.tiles[y][x]==='.')assert.equal(scene.tiles[y][x],'.');
          if(scene.tiles[y][x]==='.')assert.ok(fieldRoute(scene,{x:2,y:4},{x,y}),scene.id+' '+x+','+y);
        }
      }
    }
  }
});

test('the microphone opens a real sound desk, while the bell keeps a battle and no desk', () => {
  const met=examine(atChapter(0),'member');
  let mic=examine(finish(met,0),'forward');
  const bell=examine(finish(met,1),'forward');
  assert.equal(currentScene(bell).objects.some(o=>o.id==='console'),false);
  assert.equal(examine(bell,'guardian').choice.target.kind,'battle');
  const skipped=finish(examine(mic,'console'));
  assert.equal(skipped.stats.battles,0);
  assert.deepEqual(skipped.bypassed,[CHAPTERS[0].encounters[0].id]);
  mic=finish(examine(skipped,'console'));
  assert.deepEqual(mic.defeated,skipped.defeated);
  assert.equal(examine(mic,'forward').room,1,'power alone does not solve the puzzle');
  for(const i of [0,1,2])mic=control(mic,i,'press');
  assert.equal(examine(mic,'forward').room,2);
});

test('paper city can be solved without combat after matching both worlds with the paper boat', () => {
  for(const route of [0,1]){
    let s=examine(finish(examine(atChapter(2),'member'),route),'forward');
    s=finish(examine(s,'desk'));
    assert.deepEqual(s.bypassed,[]);
    s=finish(examine(s,'memory'));
    s=finish(examine(s,'desk'));
    assert.deepEqual(s.bypassed,[]);
    s=control(s,1,'story');
    s=control(s,0,'storyworld');
    s=control(s,1,'song');
    s=finish(examine(s,'desk'));
    assert.deepEqual(s.bypassed,[CHAPTERS[2].encounters[0].id]);
    s=control(s,0,'real');
    s=control(s,1,'meeting');
    s=control(s,2,'bind');
    assert.equal(examine(s,'forward').room,2);
  }
});

test('letter choices persist through the next venues, with an optional seat and an independent ending', () => {
  const q=finish(examine(atChapter(0),'memory')).quest;
  assert.deepEqual(q,{note:true,reply:null,guest:false});
  const endings=[];
  for(const [reply,id] of ['front','back'].entries()){
    const book=examine({...atChapter(2),quest:q},'memory');
    assert.equal(book.choice.target.kind,'reply');
    assert.equal(choose(book,'cancel').quest.reply,null);
    const letter=finish(choose(book,id));
    assert.equal(letter.quest.reply,reply);
    const station=finish(examine({...atChapter(4),quest:letter.quest},'memory'));
    const finale={...atChapter(6),quest:station.quest};
    assert.equal(finale.quest.guest,true);
    const guest=examine(finale,'guest');
    assert.match(journeyQuest(guest),/옆자리/);
    assert.ok(journeyEnding(guest).includes(guest.dialogue.lines[0]));
    endings.push(journeyEnding(guest));
  }
  assert.notEqual(...endings);
  assert.ok(!endings.includes(journeyEnding(atChapter(6))));
});

test('a player who missed all letters can still complete them in the finale without blocking the bench', () => {
  let s=examine(atChapter(6),'rest');
  assert.equal(s.mode,'explore');
  const unclaimed=journeyEnding(s);
  s=finish(examine(s,'mail'));
  assert.equal(s.quest.note,true);
  s=finish(choose(examine(s,'mail'),'back'));
  s=finish(examine(s,'mail'));
  assert.deepEqual(s.quest,{note:true,reply:1,guest:true});
  assert.deepEqual(s.records,[]);
  assert.notEqual(journeyEnding(s),unclaimed);
  assert.ok(!currentScene(s).objects.some(o=>o.id==='mail'));
  assert.ok(currentScene(s).objects.some(o=>o.id==='guest'));
});

test('every point from which a player can close a temporary passage remains walkable on reload', () => {
  const toggles=[
    [1,0,'winter','spring'],[2,0,'storyworld','real'],[3,2,'toggle','reset'],
    [4,2,'break','guard'],[5,1,'right','left']
  ];
  for(const [chapter,index,on,off] of toggles)for(const route of [0,1]) {
    const initial=examine(finish(examine(atChapter(chapter),'member'),route),'forward');
    const changed=control(initial,index,on);
    const opened=currentScene(changed);
    const lever=opened.objects.find(o=>o.id==='control-'+index);
    assert.notDeepEqual(opened.tiles,currentScene(initial).tiles);
    for(const [dx,dy] of [[0,0],[0,-1],[1,0],[0,1],[-1,0]]) {
      const position={x:lever.x+dx,y:lever.y+dy};
      if(opened.tiles[position.y][position.x]!=='.')continue;
      const closed=choose(event({...changed,position},{type:'interact',id:lever.id}),off);
      assert.deepEqual(closed.position,position);
      assert.deepEqual(currentScene(closed).tiles,currentScene(initial).tiles);
    }
  }
});
