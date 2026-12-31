import { CHAPTERS, MEMBERS, FINALE } from './content.js';
import { combatIntent, combatSupports, combatObjective, combatDevices, combatPreview } from './combat.js';
import { drawFieldProp } from './field.js';
import { TACTIC_COLS, TACTIC_ROWS, tacticalTerrain, tacticalActive, tacticalTarget, tacticalMoves, tacticalUnits, tacticalRange, tacticalApproach, tacticalEchoMax } from './tactics.js';

const tacticsFrame = { width:820, height:490 };
const tacticsPrevious = new WeakMap();
const tacticsPalettes = [
  {ground:'#86614c',shine:'#ffc08a',rim:'#4d3440',cover:'#506558',light:'#ffba66',edge:'lamp'},
  {ground:'#6c9faf',shine:'#d5fffc',rim:'#244960',cover:'#527c78',light:'#b3fbff',edge:'pine'},
  {ground:'#ae7e78',shine:'#ffd7b5',rim:'#583b56',cover:'#716177',light:'#ffc2cf',edge:'bookshop'},
  {ground:'#5c728d',shine:'#acf3ff',rim:'#253449',cover:'#446561',light:'#86e8ff',edge:'speaker'},
  {ground:'#749465',shine:'#d0eda0',rim:'#304742',cover:'#427363',light:'#dffe75',edge:'tree'},
  {ground:'#7172a1',shine:'#d1c2ff',rim:'#3d325c',cover:'#485470',light:'#caa2ff',edge:'house'},
  {ground:'#646382',shine:'#fcdc92',rim:'#302646',cover:'#486064',light:'#ffdf96',edge:'lamp'}
];
const tacticsScenery = [
  ['speaker','spotlight','case','flag','booth'],
  ['pine','pine','rock','bush','blossom'],
  ['bookshop','stack','house','lamp','tree'],
  ['speaker','wing','case','flag','spotlight'],
  ['tent','tree','flag','booth','speaker'],
  ['bookshop','poster','house','bush','lamp'],
  ['flag','speaker','lamp','spotlight','case']
];
const tacticsPoint = (x,y) => ({x:382+(x-y)*56,y:126+(x+y)*28});
const tacticsCoord = (x,y) => `${String.fromCharCode(65+x)}${y+1}`;
const tacticsUnitName = (state, id) => id === 'hero' ? '이파리' : id === 'leader' ? state.battle.name : id === 'echo' ? '잔향' : MEMBERS[id].name;
const tacticsIsAlly = id => id !== 'leader' && id !== 'echo';
const tacticsCellName = (state,p) => tacticalTerrain(state,p.x,p.y) === '+' ? '엄폐' : '평지';
const tacticsPos = p => `data-tac-pos data-x="${p.x}" data-y="${p.y}"`;
const tacticsDanger = (intent,p) => intent.danger.some(d=>d.x===p.x && d.y===p.y);
const tacticsArt = (sprite,id,chapter) => !tacticsIsAlly(id) ? sprite('cast',id==='echo'?1:chapter+1) :
  id==='hero' ? sprite('cast',0) : sprite('member',id);

const tacticsGlyphs={
  attack:'M5 16 16 5l5-2-2 5L8 19M3 13l8 8M3 21l4-4',
  defend:'M12 2 3 6v6q1 6 9 10 8-4 9-10V6ZM8 12l3 3 5-6',
  cheer:'M12 21 3 12Q-1 4 7 4q3 0 5 4 2-4 5-4 8 0 4 8Z',
  support:'M10 2q1 9 9 10-8 1-9 10-1-9-9-10 8-1 9-10ZM19 2v6M16 5h6M20 16v5M17.5 18.5h5',
  goal:'M5 22V3q3-2 8 0t8 0v11q-4 2-8 0t-8 0',
  danger:'M12 2 1 21h22ZM12 9v5M12 17v.5',
  end:'M3 12h15M13 6l6 6-6 6M22 5v14',
  step:'M2 18h8v-8h7V3M13 6l4-4 4 4M5 14l-3 4 3 4'
};
function tacticsIcon(key) {
  return `<svg class="tac-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="${tacticsGlyphs[key]}"/></svg>`;
}

function tacticsUnitButton(state,u,sprite,escape,intent) {
  const ally=tacticsIsAlly(u.id), b=state.battle, field=b.field;
  const name=tacticsUnitName(state,u.id), command=ally?'select':'target';
  const selected=ally ? field.active===u.id : field.target===u.id;
  const spent=field.acted.includes(u.id), threatened=ally && tacticsDanger(intent,u);
  const fill=ally ? state.player.hp/state.player.maxHp : u.id==='leader'? b.hp/b.maxHp : field.echo.hp/tacticalEchoMax(state);
  const marker=ally ? (spent?'완료':name) : u.id==='echo'?'잔향':b.boss?'보스':'상대';
  return `<button class="tac-unit ${ally?'tac-ally':'tac-enemy'} ${selected?'is-selected':''} ${spent?'is-spent':''} ${u.id==='echo'?'tac-echo':''} ${threatened?'is-threatened':''}"
    data-action="tactic" data-command="${command}" data-id="${u.id}" ${tacticsPos(u)} aria-pressed="${selected}" aria-label="${escape(name)} · ${tacticsCoord(u.x,u.y)} · ${spent?'행동 완료':ally?'아군 선택':'공격 대상 지정'}${threatened?' · 위험':''}" ${spent || state.mode!=='battle'?'disabled':''}>
    <span class="tac-base"></span>${tacticsArt(sprite,u.id,state.chapter)}
    <span class="tac-health"><i data-fill="${100*fill}"></i></span>
    <span class="tac-pennant">${threatened?'! ':''}${escape(marker)}</span></button>`;
}

function tacticsSkills(state,supports,sprite,escape) {
  const f=state.battle.field, guest=f.guest;
  const bench=supports.some(m=>m.guest);
  const ordered=[...supports].sort((a,b)=>Number(a.guest)-Number(b.guest));
  const swaps=f.allies.filter(u=>u.id!=='hero' && u.id!==f.active && !f.acted.includes(u.id));
  const instructions=bench ? (guest?'대기 동료의 지원을 이미 사용했어요.':'대기 동료의 기술은 전투당 한 번만 쓸 수 있어요.') :
    supports.length?'선택한 동료의 기술을 사용해요.':swaps.length?'동료를 선택한 뒤 고유 기술을 써 보세요.':'다음 턴에 동료를 선택하면 고유 기술을 쓸 수 있어요.';
  const inRange=!!tacticalApproach(state,4);
  return `<section class="support-picker" aria-label="동료의 기술"><h3>함께하는 힘</h3>
    <p>${instructions}</p>
    <div class="support-options">${ordered.map(m=>{
      const cause=m.guest && guest?'사용 완료':m.id==='gosegu' && f.cooldown?'대기 중':
        state.player.focus<m.skill.cost?'응원 부족':m.id!=='ine' && !inRange?'사거리 밖':'';
      return `<button class="support-option ${m.guest?'':'is-personal'}" data-action="support" data-id="${escape(m.id)}" ${m.available&&!cause?'':'disabled'}>
    <span class="tac-headshot">${sprite('member',m.id)}</span>
    <span><strong>${escape(m.name)} · ${escape(m.skill.name)}</strong><small>${escape(m.skill.description)}</small></span>
    <b>${cause||(m.guest?'지원':'고유')}<small>✦ ${m.skill.cost}</small></b></button>`;}).join('')}
    ${swaps.map(({id})=>`<button class="support-option" data-action="tactic" data-command="select" data-id="${id}">
      <span class="tac-headshot">${sprite('member',id)}</span><span>${escape(MEMBERS[id].name)} · ${escape(MEMBERS[id].skill.name)}</span><b>선택</b></button>`).join('')}</div></section>`;
}

function tacticsDeviceOrders(devices,escape) {
  return devices.length ? `<div class="tac-devices" role="group" aria-label="전장 장치">${devices.map(d=>{
    const status=d.ready?d.action:d.approach?(d.done?'지키기':'다가가기'):d.done&&!d.threatened?'완료':'조건 보기';
    const note=d.x>=0?tacticsCoord(d.x,d.y):'';
    const allowed=d.ready||d.approach;
    return `<button class="${d.ready?'is-ready':''} ${d.threatened?'is-threatened':''} ${d.done?'is-done':''} ${allowed?'':'is-locked'}"
      ${allowed?'data-action="tactic"':''} data-command="${d.approach&&!d.ready?'approach':'use'}" data-id="${escape(d.id)}" title="${escape(d.hint)}"
      aria-label="${escape(d.name)} ${note} · ${escape(status)} · ${escape(d.hint)}">
      <b>${d.threatened?'! ':''}${escape(d.name)}</b><span>${d.done&&!d.threatened?'✓ ':''}${note} ${escape(status)}</span></button>`;
  }).join('')}</div>` : '';
}

function tacticsStatus(b,upgrades) {
  const f=b.field;
  const effects=[
    f.guard>0 && `방어 ${Math.round(f.guard*100)}%`, f.silence && '공격 차단',
    b.exposed>0 && `약점 ${b.exposed}회`, b.counter && '반격 대기',
    f.relay && `동료 이동 +${upgrades.length>=2?2:1}`,
    f.combo && '연계 준비',f.cooldown>0 && '뒤집기 대기'
  ].filter(Boolean);
  return effects.length ? `<div class="tac-effects">${effects.map(t=>`<span>${t}</span>`).join('')}</div>` : '';
}

function tacticsForecast(state,p) {
  const forecast=combatPreview(state,p);
  const heading=p ? `${tacticsCoord(p.x,p.y)}로 ${p.cost}칸` : tacticalActive(state).id==='hero'?'이파리':MEMBERS[tacticalActive(state).id].name;
  const ground=forecast.cover?'엄폐':'평지';
  const hit=forecast.attack==null?'사거리 밖':forecast.attack===0?'기세 소진':`공격 ${forecast.attack}`;
  const tag=forecast.flank?' · 협공':'';
  const danger=forecast.damage ? `피해 −${forecast.damage}` : '피해 없음';
  const hint=forecast.hint || (p ? '이동 후' : '현재 위치');
  return {heading:heading+' · '+ground, hit:hit+tag, hp:`예상 체력 ${forecast.hp}`, hint:hint+' · '+danger};
}

export function renderTacticalBattle(state, {sprite,world,escape,supportOpen}) {
  const b=state.battle, field=b.field, active=tacticalActive(state), target=tacticalTarget(state);
  const moves=tacticalMoves(state), intent=combatIntent(state), playing=state.mode==='battle';
  const devices=combatDevices(state), supports=combatSupports(state);
  const name=tacticsUnitName(state,active.id), attack=combatPreview(state).attack;
  const fieldName=state.chapter===6 ? FINALE.phases[b.phase] : CHAPTERS[state.chapter].locations[state.room];
  const left=field.allies.length-field.acted.length, reach=tacticalRange(active), approach=tacticalApproach(state,reach);
  const roll=field.allies.map(u=>{
    const spent=field.acted.includes(u.id);
    return `<button class="tac-roll-unit" data-action="tactic" data-command="select" data-id="${u.id}" aria-pressed="${u.id===active.id}" ${spent||!playing?'disabled':''}>
      <span class="tac-headshot">${tacticsArt(sprite,u.id,state.chapter)}</span><span>${escape(tacticsUnitName(state,u.id))}</span>${spent?'<b>✓</b>':''}</button>`;
  }).join('');
  const moveButton=(p,onMap)=>`<button class="${onMap?'tac-destination':'tac-list-destination'}" data-action="tactic" data-command="move" ${onMap?tacticsPos(p):`data-x="${p.x}" data-y="${p.y}"`}
    aria-label="${tacticsCoord(p.x,p.y)} ${tacticsCellName(state,p)}로 ${p.cost}칸 이동${tacticsDanger(intent,p)?' · 위험':''}">${onMap?'':`${tacticsCoord(p.x,p.y)} · ${tacticsCellName(state,p)}${tacticsDanger(intent,p)?' !':''}`}</button>`;
  const targets=[field.leader,...(field.echo?.hp>0?[field.echo]:[])].map(u=>{
    const boss=u.id==='leader', hp=boss?b.hp:u.hp, max=boss?b.maxHp:tacticalEchoMax(state);
    return `<button class="tac-target" data-action="tactic" data-command="target" data-id="${u.id}" aria-pressed="${u.id===target.id}" ${playing?'':'disabled'}>
      <b>${escape(tacticsUnitName(state,u.id))}</b><span>${hp}<small> / ${max}</small></span>
      <span class="tac-health"><i data-fill="${hp/max*100}"></i></span></button>`;
  }).join('');
  const skill=supports.find(m=>!m.guest);
  const guest=supports.some(m=>m.guest);
  const action=(id,key,label,sub,disabled=false)=>`<button class="tac-action tac-${id}" data-action="battle" data-move="${id}" ${disabled?'disabled':''}>
    ${tacticsIcon(id)}<b>${label}</b><small>${sub}</small><kbd>${key}</kbd></button>`;
  const commands=playing?`<div class="tac-commands" role="group" aria-label="전투 행동">
    ${action('attack',1,approach?.cost?'접근 공격':'공격',attack==null?'사거리 밖':attack===0?'응원 +1':`피해 ${attack}`,attack==null)}
    ${action('defend',2,'방어','피해 −76%')}
    ${action('cheer',3,'응원',`응원 +${3+state.upgrades.filter(u=>u==='bond').length}`)}
    <button class="tac-action tac-support" data-action="support-toggle" aria-expanded="${supportOpen}">
    ${tacticsIcon('support')}<b>${supportOpen?'접기':skill?'고유 기술':guest?'동료 지원':'동료 기술'}</b><small>${skill?escape(skill.skill.name):guest?(field.guest?'사용 완료':'전투당 1회'):'동료 선택'}</small><kbd>4</kbd></button>
    </div>${supportOpen?tacticsSkills(state,supports,sprite,escape):''}`:'';
  const status=tacticsForecast(state);
  return `<section class="tac-panel" aria-label="전술 전장">
    <header class="tac-heading">
      <div class="tac-turn"><b>${b.turn+1}턴</b><span>${playing?'아군 차례':'전투 종료'}</span></div>
      <div class="tac-targets" role="group" aria-label="공격 대상 선택">${targets}</div>
      <h2>${escape(fieldName)}</h2>
    </header>
    <div class="tac-plans">
      <div class="tac-goal">${tacticsIcon('goal')}<span>${escape(combatObjective(state))}</span></div>
      <div class="tac-intent">${tacticsIcon('danger')}<span><strong>${escape(intent.name)}</strong> · ${escape(intent.text)}</span><b>예상 −${intent.damage}</b></div>
    </div>
    <div class="tac-roll" role="group" aria-label="행동할 아군"><span>남은 행동 <strong>${left}</strong></span>${roll}</div>
    <div class="tac-field">${world(state.chapter)}
      <div class="tac-surface">
        <canvas class="tac-art" width="1230" height="735" aria-hidden="true"></canvas>
        <div class="tac-pieces" role="group" aria-label="전장 배치">
          ${playing ? moves.map(p=>moveButton(p,true)).join('') : ''}
          ${devices.filter(d=>d.x>=0).map(d=>`<span class="tac-site ${d.done?'is-done':''} ${d.threatened?'is-threatened':''}" data-site="${escape(d.id)}" ${tacticsPos(d)} aria-hidden="true">${tacticsCoord(d.x,d.y)}</span>`).join('')}
          ${tacticalUnits(state).map(u=>tacticsUnitButton(state,u,sprite,escape,intent)).join('')}
        </div>
      </div>
    </div>
    <div class="tac-legend"><span><i></i>이동</span><span><i></i>위험</span><span>${tacticsIcon('defend')}엄폐 −35%</span>${devices.length?'<span>◆ 장치</span>':''}</div>
    <div class="tac-orders">
      ${playing?`<div class="tac-forecast" aria-live="polite">
        <div><b>${escape(status.heading)}</b><span>${escape(status.hit)}</span><strong>${escape(status.hp)}</strong></div>
        <p>${escape(status.hint)}</p>
        <div class="tac-confirm" hidden><button type="button" data-action="tactic" data-command="move">여기로 이동</button><button type="button">취소</button></div>
      </div>
      ${tacticsStatus(b,state.upgrades)}${tacticsDeviceOrders(devices,escape)}
      ${commands}
      <div class="tac-more">
        <details class="tac-move-list"><summary>${tacticsIcon('step')}${moves.length?'이동 칸 목록':'이동 완료'}</summary>
          <div>${moves.length?moves.map(p=>moveButton(p,false)).join(''):'이동은 차례마다 한 번만 할 수 있어요.'}</div></details>
        <button class="tac-end" data-action="battle" data-move="end">${tacticsIcon('end')}턴 종료</button>
      </div>`:`<p>${escape(name)} 일행이 잠시 물러납니다.</p>`}
    </div></section>
    <div class="battle-log" aria-label="전투 기록">${state.log.slice(0,4).reverse().map(line=>`<p>${escape(line)}</p>`).join('')}</div>`;
}

function tacticsShape(ctx,points,fill,stroke) {
  ctx.beginPath(); ctx.moveTo(...points[0]);
  for (const p of points.slice(1)) ctx.lineTo(...p);
  ctx.closePath(); ctx.fillStyle=fill; ctx.fill();
  if (stroke) { ctx.strokeStyle=stroke; ctx.stroke(); }
}

function tacticsHalo(g,x,y,r,tint) {
  const glow=g.createRadialGradient(x,y,0,x,y,r);
  glow.addColorStop(0,tint+'d9');glow.addColorStop(.23,tint+'7a');glow.addColorStop(1,tint+'00');
  g.fillStyle=glow;g.fillRect(x-r,y-r,r*2,r*2);
}

function tacticsGlowStage(g,state,pal,random) {
  const chapter=state.chapter, rand=random(54+chapter),light=pal.light;
  // The upper concourse changes with the venue. A full audience and six beams
  // appear at the encore in the colours of the reunited party.
  const wash=g.createLinearGradient(0,0,0,490);
  wash.addColorStop(0,pal.rim+'aa');wash.addColorStop(.65,'#0c202554');wash.addColorStop(1,'#080f1dce');
  g.fillStyle=wash;g.fillRect(0,0,820,490);
  const colours=Object.values(MEMBERS).map(m=>m.color);
  if(chapter===4 || chapter===6) {
    for(let i=0;i<7;i++)for(let j=0;j<68;j++) {
      const x=j*12+rand()*6,y=15+i*14+Math.sin(j/68*Math.PI)*50;
      const tint=colours[(j*5+i)%6];
      g.fillStyle='#15122c';g.beginPath();g.arc(x,y,5,0,Math.PI*2);g.fill();
      if(rand()>.35){
        g.lineWidth=2.8;g.strokeStyle=tint;g.beginPath();g.moveTo(x+4,y);g.lineTo(x+rand()*9,y-5-rand()*6);g.stroke();
        tacticsHalo(g,x+4,y-8,9,tint);
      }
    }
  }
  if([0,3,4,6].includes(chapter)) {
    const count=chapter===6?6:4;
    g.save();g.globalCompositeOperation='screen';
    for(let i=0;i<count;i++) {
      const colour=chapter===6?colours[i]:light;
      const x=30+i*760/(count-1), center=410+(x-410)*.76, y=219+Math.abs(center-410)*.36;
      const ray=g.createLinearGradient(0,0,0,y);
      ray.addColorStop(0,colour+'93');ray.addColorStop(1,colour+'00');
      tacticsShape(g,[[x-6,0],[x+6,0],[center+80,y],[center-80,y]],ray);
      tacticsHalo(g,x,0,55,colour);
    }
    g.restore();
  }
  if(chapter===0 || chapter===2) {
    for(const x of [0,410]){
      g.strokeStyle='#241f30';g.lineWidth=3;g.beginPath();g.moveTo(x,-12);g.quadraticCurveTo(x+205,98,x+410,-12);g.stroke();
      for(let j=1;j<11;j++) {
        const f=j/11, px=x+f*410, py=-12+220*f*(1-f)+5;
        const tint=j%3===0?'#f49889':light;
        tacticsHalo(g,px,py,22,tint);
        g.fillStyle='#fff6c7';g.beginPath();g.ellipse(px,py,3.5,5,0,0,Math.PI*2);g.fill();
      }
    }
  }
  if(chapter===5) {
    g.save();g.translate(416,40);g.scale(1,.31);
    for(let i=0;i<4;i++) {
      g.lineWidth=5;g.strokeStyle=light+'aa';g.setLineDash([55,13,12,13]);
      g.beginPath();g.arc(0,0,100+i*36,0,Math.PI*2);g.stroke();
    }
    g.restore();
  }
  for(let i=0;i<(chapter===1?220:75);i++) {
    const x=rand()*820,y=rand()*490,r=1+rand()*2;
    g.fillStyle=chapter===1?'#fffde6cb':light+'ab';
    g.beginPath();g.arc(x,y,r,0,Math.PI*2);g.fill();
  }
  g.lineWidth=1;
}

function tacticsTerrainMark(g,p,terrain,threat,moving) {
  g.save();g.translate(p.x,p.y);
  if(threat) {
    g.save();
    g.lineWidth=2;
    tacticsShape(g,[[0,-27],[55,0],[0,27],[-55,0]],'#be283891','#ffb183');
    g.clip();g.lineWidth=5;g.strokeStyle='#ffaaa388';
    for(let x=-70;x<=70;x+=15){
      g.beginPath();g.moveTo(x-18,28);g.lineTo(x+18,-28);g.stroke();
    }
    g.restore();
    tacticsShape(g,[[0,4],[11,21],[-11,21]],'#692237','#ffdcc1');
    g.fillStyle='#fff4d6';g.fillRect(-1.7,10,3.4,5);g.fillRect(-1.7,16.5,3.4,2.8);
  }
  if(moving) {
    g.lineWidth=2.3;
    tacticsShape(g,[[0,-23],[47,0],[0,23],[-47,0]],threat?'#FFFFFF07':'#2ec6a251','#9cffea');
    g.fillStyle='#cbfff4';g.beginPath();g.arc(0,-8,3,0,Math.PI*2);g.fill();
  }
  if(terrain==='+'){
    g.lineWidth=2;
    tacticsShape(g,[[-30,-5],[-20,-10],[-10,-5],[-12,5],[-20,10],[-28,5]],'#254f50','#faf1c8');
    tacticsShape(g,[[-20,-6],[-14,-3],[-16,3],[-20,6]],'#faf1c8');
  }
  g.restore();
}

// In an isometric view a figure standing one row ahead can completely hide
// a device. Keep its coordinate visible with a short leader to a free spot.
function tacticsSiteLabels(state) {
  const figures=tacticalUnits(state).map(u=>tacticsPoint(u.x,u.y));
  const sites=[];
  for(const d of combatDevices(state)) {
    if(d.x<0)continue;
    const p=tacticsPoint(d.x,d.y);
    const offsets=[[0,17],[-54,14],[54,14],[0,-73],[-57,-47],[57,-47],[0,55],[-88,6],[88,6]];
    const labels=offsets.map(([dx,dy])=>({x:p.x+dx,y:p.y+dy}));
    const label=labels.find(q=>q.x>45 && q.x<775 && q.y>24 && q.y<467 &&
      !figures.some(u=>Math.abs(q.x-u.x)<68 && q.y>u.y-128 && q.y<u.y+24) &&
      !sites.some(s=>Math.abs(s.label.x-q.x)<76 && Math.abs(s.label.y-q.y)<38)) || labels[0];
    sites.push({...d,point:p,label});
  }
  return sites;
}

function tacticsDeviceArt(g,state,points) {
  if([0,4,6].includes(state.chapter) && points.length>1){
    g.save();g.setLineDash([9,5]);g.lineWidth=2.6;g.strokeStyle='#ffda8996';
    g.beginPath();
    for(const d of points)g.lineTo(d.point.x,d.point.y);
    g.stroke();g.restore();
  }
  for(const d of points) {
    const p=d.point, tint=d.threatened?'#ffa28d':d.done?'#c4ffab':'#ffd789';
    const lit=d.done || d.ready;
    g.save();g.translate(p.x,p.y);g.lineJoin='round';g.lineWidth=2.4;
    if(d.label.x!==p.x || d.label.y<p.y) {
      g.beginPath();g.moveTo(0,0);g.lineTo(d.label.x-p.x,d.label.y-p.y);
      g.strokeStyle='#34253f';g.lineWidth=6;g.stroke();
      g.strokeStyle=tint;g.lineWidth=2.4;g.stroke();
    }
    if(lit) {
      const cone=g.createLinearGradient(0,-119,0,6);
      cone.addColorStop(0,tint+'00');cone.addColorStop(1,tint+'ad');
      tacticsShape(g,[[-10,0],[10,0],[44,-119],[-44,-119]],cone);
    }
    tacticsShape(g,[[0,-19],[37,0],[0,19],[-37,0]],'#34253fbb',tint);
    g.save();g.scale(1,.45);tacticsHalo(g,0,0,46,tint);g.restore();
    tacticsHalo(g,0,-27,lit?44:25,tint);
    g.strokeStyle='#402d4a';g.lineWidth=7;g.beginPath();g.moveTo(0,0);g.lineTo(0,-19);g.stroke();
    g.lineWidth=2.6;g.strokeStyle=tint;g.stroke();
    tacticsShape(g,[[0,-50],[19,-30],[0,-10],[-19,-30]],'#27293e',tint);
    const glyph=d.threatened?'!':d.done?'✓':d.icon;
    g.textAlign='center';g.textBaseline='middle';g.fillStyle=tint;g.font='bold 21px "Gowun Dodum",sans-serif';
    g.fillText(glyph,0,-29);g.restore();
  }
}

function paintTacticalField(ctx,state,sites) {
  const pal = tacticsPalettes[state.chapter];
  const intent=combatIntent(state);
  const moves = new Set(tacticalMoves(state).map(p=>p.y*7+p.x));
  ctx.setTransform(ctx.canvas.width/tacticsFrame.width,0,0,ctx.canvas.height/tacticsFrame.height,0,0);
  ctx.clearRect(0,0,tacticsFrame.width,tacticsFrame.height);
  const random = seed => { let v=seed+1; return () => {v=(Math.imul(v,1664525)+1013904223)>>>0;return v/4294967296;}; };
  const prop = (kind,p,size,variant) => {
    ctx.save(); drawFieldProp(ctx,kind,p.x,p.y,size,state.chapter,variant); ctx.restore();
  };
  const scenery=tacticsScenery[state.chapter];
  tacticsGlowStage(ctx,state,pal,random);
  ctx.save();ctx.translate(411,325);ctx.scale(1,.46);tacticsHalo(ctx,0,0,424,pal.light);ctx.restore();
  // Two raised verges frame the back of the playable ground. Dress them
  // with the actual venue's equipment, buildings or winter canopy.
  for(let rank=0;rank<8;rank++) {
    const borders=[];
    if(rank<7) borders.push([rank,-.86]);
    if(rank<6) borders.push([-.86,rank]);
    for(const [x,y] of borders) {
      const {x:u,y:v}=tacticsPoint(x,y);
      tacticsShape(ctx,[[u,v-19],[u+51,v],[u,v+21],[u-51,v]],pal.cover,pal.rim);
      tacticsShape(ctx,[[u-51,v],[u,v+21],[u,v+32],[u-51,v+10]],pal.rim);
      const n=rank*3+(x<0 ? 1 : 0), kind=scenery[n%scenery.length];
      prop(kind,{x:u-9,y:v+1},rank===0 ? 53 : 68+(n%3)*9,n%4);
      prop(state.chapter===1 ? 'pine' : state.chapter===2 ? 'stack' : 'bush',{x:u+17,y:v+8},state.chapter===1 ? 57 : 31,(n+1)%4);
      if(kind==='lamp' || kind==='spotlight')tacticsHalo(ctx,u-10,v-48,43,pal.light);
    }
  }
  for (let y=0;y<6;y++) for (let x=0;x<7;x++) {
    const {x:px,y:py}=tacticsPoint(x,y), kind=tacticalTerrain(state,x,y);
    const p0=[px,py-28],p1=[px+56,py],p2=[px,py+28],p3=[px-56,py];
    for(const side of [-1,1]) {
      if(side===1 ? x!==6 : y!==5)continue;
      const outer=side===1?p1:p3;
      tacticsShape(ctx,[outer,p2,[px,py+50],[outer[0],py+22]],pal.rim,'#241d32');
      tacticsShape(ctx,[[outer[0],py+4],[px,py+32],[px,py+35],[outer[0],py+7]],pal.light+'ae');
      ctx.fillStyle=pal.light;ctx.fillRect(px+side*28-2,py+25,4,4);
    }
    const fringe=kind==='#' || kind==='+';
    const material=ctx.createLinearGradient(px-20,py-24,px+20,py+24);
    material.addColorStop(0,fringe?pal.cover:pal.ground);
    material.addColorStop(1,fringe?pal.rim:pal.shine);
    tacticsShape(ctx,[p0,p1,p2,p3],material,'#1727209c');
    tacticsShape(ctx,[p0,p1,p2,p3],(x+y)%2?'#111c353b':'#10212b56');
    const rand=random(87+x*1117+y*523+state.chapter*793);
    if (!fringe && ![1,4].includes(state.chapter)) {
      const point=(a,c)=>[px+(a-c)*56,py+(a+c-1)*28];
      const rows=state.chapter===0 ? 4 : 3;
      for(let row=0;row<rows;row++) for(let segment=-1;segment<2;segment++) {
        const off=(row+y*rows)%2*.25;
        const left=Math.max(0,segment*.5+off),right=Math.min(1,(segment+1)*.5+off);
        if(right<=left) continue;
        const near=row/rows,far=(row+1)/rows;
        tacticsShape(ctx,[point(left,near),point(right,near),point(right,far),point(left,far)],
          rand()>.5 ? '#f1e3ae19' : '#281e2714','#3d413043');
      }
    }
    for (let j=0;j<(fringe ? 65 : 24);j++) {
      const a=rand()-.5,c=rand()-.5, u=px+(a-c)*52, v=py+(a+c)*22;
      ctx.fillStyle = j%3 ? '#312b2930' : pal.shine;
      ctx.fillRect(Math.round(u),Math.round(v),2+Math.floor(rand()*5),1+Math.floor(rand()*2));
    }
    if (state.chapter===1 && !fringe && (x+y)%3===0) {
      for(let j=0;j<9;j++) {
        const a=px-20+rand()*32,c=py-7+rand()*11;
        tacticsShape(ctx,[[a-7,c],[a-1,c-2],[a+8,c],[a+2,c+2]],'#e5e9de9c');
      }
    }
    if (kind==='+') {
      // Packed, mossy cover with a low stone breastwork on its far edge.
      for(let i=0;i<5;i++) {
        const u=px-31+i*7,v=py-9-i*2;
        tacticsShape(ctx,[[u-4,v],[u,v-5],[u+5,v-4],[u+6,v],[u+1,v+2]],pal.shine,pal.rim);
      }
    }
    if(kind!=='#')tacticsTerrainMark(ctx,{x:px,y:py},kind,tacticsDanger(intent,{x,y}),moves.has(y*7+x)&&state.mode==='battle');
  }
  // Dressing is painted back to front after the complete ground plane so
  // adjacent floor faces do not erase the silhouettes of upright props.
  for (let rank=0;rank<12;rank++) for (let y=0;y<TACTIC_ROWS;y++) {
    const x=rank-y;
    if(x<0 || x>=TACTIC_COLS || tacticalTerrain(state,x,y)!=='#') continue;
    const p=tacticsPoint(x,y);
    prop((x===0 || y===0) ? pal.edge : scenery[(x+2*y)%scenery.length],p,(x===0 || y===0) ? 74 : 57,x+y);
  }
  tacticsDeviceArt(ctx,state,sites);
}

function tacticsPosition(node,point) {
  node.style.left=point.x/tacticsFrame.width*100+'%';
  node.style.top=point.y/tacticsFrame.height*100+'%';
}

// Hover and keyboard focus preview without altering the save. Touch users can
// inspect a tile first and then confirm from a larger button below the field.
function tacticsBindPreview(root,state) {
  const status=root.querySelector('.tac-forecast');
  if(!status)return;
  const moves=tacticalMoves(state);
  const [heading,hit,hp]=status.firstElementChild.children;
  const detail=status.querySelector('p'), confirm=status.querySelector('.tac-confirm');
  const [accept,cancel]=confirm.children;
  const cells=Array.from(root.querySelectorAll('.tac-destination'));
  const menu=root.querySelector('.tac-move-list');
  const reveal=node=>node?.scrollIntoView({block:'nearest',behavior:'instant'});
  menu.addEventListener('toggle',()=>{
    if(menu.open)reveal(menu.querySelector('button'));
  });
  const locate=node=>moves.find(p=>p.x===Number(node.dataset.x)&&p.y===Number(node.dataset.y));
  const origins=new Map(cells.map(cell=>[locate(cell),cell]));
  let pending=null, lastTouch=false;
  function preview(point) {
    const info=tacticsForecast(state,point);
    heading.textContent=info.heading;hit.textContent=info.hit;
    hp.textContent=info.hp;detail.textContent=info.hint;
    for(const cell of cells)cell.classList.remove('is-preview','is-route');
    for(let step=point;step?.cost;step=step.parent) {
      origins.get(step)?.classList.add(step===point?'is-preview':'is-route');
    }
    status.classList.toggle('is-preview',!!point);
  }
  function clear() {
    pending=null;confirm.hidden=true;
    delete accept.dataset.x;delete accept.dataset.y;
    preview();
  }
  // Locked devices still explain their prerequisites on tap and focus.
  const sites=Array.from(root.querySelectorAll('.tac-site'));
  const devices=combatDevices(state);
  for(const button of root.querySelectorAll('.tac-devices button,.tac-attack')) {
    const site=sites.find(el=>el.dataset.site===button.dataset.id);
    const device=devices.find(d=>d.id===button.dataset.id);
    const dest=device ? device.approachPoint : tacticalApproach(state,tacticalRange(tacticalActive(state)));
    const point=dest && moves.find(p=>p.x===dest.x && p.y===dest.y);
    const show=()=>{
      if(pending)return;
      if(point)preview(point);
      site?.classList.add('is-preview');
      if(device && !point)detail.textContent=button.title;
    };
    const hide=()=>{
      site?.classList.remove('is-preview');
      if(!pending)preview();
    };
    button.addEventListener('pointerenter',event=>{if(event.pointerType==='mouse')show();});
    button.addEventListener('pointerleave',event=>{if(event.pointerType==='mouse')hide();});
    button.addEventListener('focus',()=>{if(button.matches(':focus-visible'))show();});
    button.addEventListener('blur',hide);
    if(button.classList.contains('is-locked'))button.addEventListener('click',()=>{clear();show();});
  }
  cancel.addEventListener('click',clear);
  root.querySelector('.tac-panel').addEventListener('keydown',event=>{
    if(pending && event.key==='Escape'){event.preventDefault();event.stopPropagation();clear();}
  });
  for(const button of root.querySelectorAll('.tac-destination,.tac-list-destination')) {
    const point=locate(button);
    button.addEventListener('pointerenter',event=>{ if(!pending && event.pointerType==='mouse')preview(point); });
    button.addEventListener('pointerleave',()=>{ if(!pending)preview(); });
    button.addEventListener('focus',()=>{if(!pending)preview(point);});
    button.addEventListener('blur',()=>{if(!pending)preview();});
    button.addEventListener('pointerdown',event=>{lastTouch=event.pointerType==='touch'||event.pointerType==='pen';});
    button.addEventListener('click',event=>{
      if(!event.detail || !lastTouch || point===pending)return;
      event.stopPropagation();
      pending=point;preview(point);confirm.hidden=false;
      accept.dataset.x=point.x;accept.dataset.y=point.y;
      accept.textContent=tacticsCoord(point.x,point.y)+' 이동 확정';
      reveal(status);
    });
  }
}

function tacticsAnimate(root,state,before,lastAction) {
  const b=state.battle,field=root.querySelector('.tac-pieces'),bounds=field.getBoundingClientRect();
  const prior=tacticalUnits(before);
  const element=id=>field.querySelector(`.tac-unit[data-id="${id}"]`);
  const motion=(el,frames,duration,delay=0)=>{
    return el.animate(frames,{duration,delay,fill:'backwards',easing:'ease-out'});
  };
  const next=tacticalUnits(state),actor=before.battle.field.active;
  const foeTurn=b.turn>before.battle.turn || state.mode==='defeat';
  const acted=foeTurn || b.field.acted.length>before.battle.field.acted.length;
  const action=lastAction?.move==='end'?'end':b.lastMove,skill=MEMBERS[action];
  const device=lastAction?.command==='use' && combatDevices(before).find(d=>d.id===lastAction.id);
  let travel=0;
  for(const unit of next) {
    const old=prior.find(u=>u.id===unit.id), el=element(unit.id);
    if(!old || (old.x===unit.x && old.y===unit.y))continue;
    const to=tacticsPoint(unit.x,unit.y);
    const path=[];
    // The path parents come from the same breadth-first search as the engine.
    // Retrace them to walk around obstacles even on an automatic approach.
    if(unit.id===actor && action!=='end') {
      const end=tacticalMoves(before).find(p=>p.x===unit.x && p.y===unit.y);
      for(let p=end;p;p=p.parent)path.unshift(p);
    }
    if(!path.length)path.push(old,unit);
    const frames=path.map(step=>{
      const from=tacticsPoint(step.x,step.y);
      const x=(from.x-to.x)*bounds.width/tacticsFrame.width,y=(from.y-to.y)*bounds.height/tacticsFrame.height;
      return {translate:`${x}px ${y}px`};
    });
    const duration=140+55*(path.length-1);
    if(unit.id===actor)travel=duration;
    motion(el,frames,duration,!tacticsIsAlly(unit.id)&&foeTurn?670:0);
  }
  if(!acted)return;
  const source=next.find(u=>u.id===actor),target=tacticalTarget(before);
  const windup=Math.max(0,travel-120);
  const partyLoss=before.player.hp-state.player.hp;
  const loss=target.id==='leader' ? before.battle.hp-b.hp : before.battle.field.echo.hp-(b.field.echo?.hp||0);
  const color=skill?.color || (action==='defend'?'#8de7ff':action==='cheer'?'#b7f69b':'#ffd48a');
  const fx=(unit,kind,tint,dy=0)=>{
    const el=document.createElement('span'),p=tacticsPoint(unit.x,unit.y);
    el.className='tac-'+kind;el.setAttribute('aria-hidden','true');
    el.style.color=tint;
    tacticsPosition(el,{x:p.x,y:Math.max(25,p.y+dy)});
    field.append(el);
    return el;
  };
  function pop(unit,label,tint,delay) {
    const tag=fx(unit,'pop',tint,-91);tag.textContent=label;
    const a=motion(tag,[{opacity:0,translate:'-50% 5px'},{opacity:1,translate:'-50% -5px',offset:.17},
      {opacity:1,translate:'-50% -10px',offset:.76},{opacity:0,translate:'-50% -25px'}],960,delay);
    a.onfinish=()=>tag.remove();
  }
  function pulse(unit,tint,delay) {
    const light=fx(unit,'pulse',tint);
    const a=motion(light,[{opacity:0,scale:'.3'},{opacity:1,scale:'.68',offset:.25},{opacity:0,scale:'1.3'}],520,delay);
    a.onfinish=()=>light.remove();
  }
  function impact(unit,tint,delay) {
    const el=element(unit.id);
    if(el)motion(el.querySelector('.sprite'),[{translate:'0 0'},{filter:'brightness(2.1)',translate:'4px -3px'},{translate:'-3px 0'},{translate:'0 0'}],290,delay);
    pulse(unit,tint,delay);
  }
  // A different silhouette for each character keeps a bench assist legible
  // even when the acting unit isn't the owner of the skill.
  function flourish(unit,kind,tint,delay) {
    const count=kind==='jingburger'?10:7;
    const size=Math.min(80,bounds.width*.115);
    for(let i=0;i<count;i++) {
      const fleck=fx(unit,'fleck',tint,-44);
      fleck.dataset.skill=kind;
      const theta=i*Math.PI*2/count;
      const dx=Math.cos(theta)*size,dy=(Math.sin(theta)-.3)*size*.75;
      const frames=[
        {opacity:0,scale:'.25',translate:'0 0',rotate:theta+'rad'},
        {opacity:1,scale:'1',offset:.28},
        {opacity:.9,offset:.7},
        {opacity:0,scale:'.5',translate:`${dx}px ${dy}px`,rotate:(theta+(kind==='jingburger'?0:2.2))+'rad'}
      ];
      const a=motion(fleck,frames,450+i*15,delay+(i%2)*32);
      a.onfinish=()=>fleck.remove();
    }
  }
  if(action!=='end') {
    const sprite=element(actor)?.querySelector('.sprite');
    if(sprite)motion(sprite,[{translate:'0 0'},{translate:'-4px 0'},{translate:'6px -6px'},{translate:'0 0'}],290,65+windup);
    pulse(source,color,110+windup);
  }
  if(device) {
    const place=device.x<0 ? source : device;
    if(place!==source)pulse(place,'#ffdd85',205);
    pop(place,device.name+' · '+device.action,'#ffdd85',130);
  }
  else if(skill) {
    pop(source,skill.skill.name,color,60+windup);
    if(action==='ine') {
      for(const ally of b.field.allies)flourish(ally,action,color,140);
    } else flourish(target,action,color,355+windup);
  }
  else if(action==='defend')pop(source,'방어','#9ce4ff',45);
  else if(action==='cheer')pop(source,partyLoss<0?`회복 +${-partyLoss}`:'응원',color,45);
  if(loss>0 || action==='attack') {
    const from=tacticsPoint(source.x,source.y),to=tacticsPoint(target.x,target.y);
    const dx=(to.x-from.x)*bounds.width/tacticsFrame.width,dy=(to.y-from.y)*bounds.height/tacticsFrame.height;
    const beam=fx(source,'bolt',color,-36);
    const a=motion(beam,[{opacity:0,translate:'0 0'},{opacity:1,translate:`${dx*.23}px ${dy*.23-16}px`,offset:.27},
      {opacity:1,translate:`${dx}px ${dy}px`}],230,150+windup);
    a.onfinish=()=>beam.remove();
    impact(target,color,365+windup);
    pop(target,loss>0?'−'+loss:'기세 소진','#ffe39f',370+windup);
  }
  if(foeTurn) {
    const intent=combatIntent(before);
    const threatened=b.field.allies.filter(u=>tacticsDanger(intent,u));
    const victim=threatened[0] || b.field.allies[0];
    const strikeAt=(action==='end'?110:540)+windup;
    const interrupted=loss>0 && (target.id==='echo' ? !b.field.echo?.hp :
      b.hp===1 || (before.battle.hp>b.maxHp/2 && b.hp<=b.maxHp/2));
    if(b.field.silence || before.battle.field.silence || action==='gosegu' || device?.id==='bell' || interrupted) {
      pop(b.field.leader,'행동 차단','#aceeff',strikeAt);
    } else {
      for(const cell of intent.danger) {
        const warning=fx(cell,'hit-tile','#ff976c');
        const a=motion(warning,[{opacity:0},{opacity:.78,offset:.33},{opacity:0}],380,strikeAt-90);
        a.onfinish=()=>warning.remove();
      }
      for(const u of threatened.length?threatened:[victim])impact(u,'#ff967a',strikeAt);
      if(partyLoss>0)pop(victim,'일행 −'+partyLoss,'#ffb59e',strikeAt+60);
    }
  }
}

export function mountTacticalBattle(root,state,lastAction=null) {
  const canvas=root.querySelector('.tac-art');
  if(!canvas || !state.battle)return;
  const sites=tacticsSiteLabels(state);
  paintTacticalField(canvas.getContext('2d'),state,sites);
  for(const el of root.querySelectorAll('[data-tac-pos]')) {
    const x=Number(el.dataset.x), y=Number(el.dataset.y);
    const site=el.dataset.site && sites.find(s=>s.id===el.dataset.site);
    tacticsPosition(el,site ? site.label : tacticsPoint(x,y));
    if(el.classList.contains('tac-unit'))el.style.zIndex=String(5+x+y);
  }
  tacticsBindPreview(root,state);
  const before=tacticsPrevious.get(root);
  tacticsPrevious.set(root,state);
  // The mobile command column may end right at the bottom of the screen.
  // Expose the first actual option and return to the board after casting.
  const skills=root.querySelector('.tac-orders .support-picker');
  if(skills) (skills.querySelector('.support-option') || skills).scrollIntoView({block:'nearest',behavior:'instant'});
  else if(lastAction?.type==='support' && state.mode==='battle') {
    root.querySelector('.tac-roll').scrollIntoView({block:'nearest',behavior:'instant'});
  }
  if(!lastAction || !before || before.battle.id!==state.battle.id || before.battle.phase!==state.battle.phase ||
      state.battle.turn<before.battle.turn || document.documentElement.dataset.reducedMotion==='true' ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
  tacticsAnimate(root,state,before,lastAction);
}
