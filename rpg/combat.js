import { MEMBERS, FINALE } from './content.js';
import { createTacticalField, tacticalBoard, tacticalSites, tacticalCommand, tacticalActive, tacticalTarget, tacticalTerrain, tacticalRange, tacticalStep, tacticalApproach, tacticalFlank, tacticalUnits, advanceTacticalEnemy, TACTIC_ROWS, TACTIC_COLS } from './tactics.js';

// The encounter and the save contain only game state. All labels, targeting,
// previews and the enemy turn are derived from the same public position.
const combatDistance = (a,b) => Math.abs(a.x-b.x) + Math.abs(a.y-b.y);
const combatName = id => MEMBERS[id]?.name || '이파리';
const combatCell = p => String.fromCharCode(65 + p.x) + (p.y + 1);
function combatLog(state,text) { state.log = [text,...state.log].slice(0,8); }
function combatFocus(state,amount) {
  state.player.focus = Math.max(0,Math.min(6 + state.upgrades.filter(u=>u==='bond').length,state.player.focus+amount));
}
function combatHeal(state,amount) { state.player.hp = Math.min(state.player.maxHp,state.player.hp+amount); }

export function startCombat(state, encounter, phase=0) {
  const maxHp = encounter.maxHp + phase * 26;
  const guest = Boolean(phase && state.battle?.field?.guest);
  state.battle = {...encounter, maxHp, hp:maxHp, phase, turn:0, previousMove:null, lastMove:null,
    counter:false, exposed:state.chapter===0 && encounter.boss && state.routes?.[0]===0 ? 2 : 0};
  state.battle.field = createTacticalField(state);
  state.battle.field.guest = guest;
  state.mode='battle'; state.choice=null; state.dialogue=null; state.pending=null;
  state.checkpoint = {id:encounter.id, phase, chapter:state.chapter, room:state.room, position:{...state.position}};
  combatLog(state, combatObjective(state));
}

const combatLamps = [['왼쪽 등','✦','점등'],['가운데 등','✦','점등'],['오른쪽 등','✦','점등']];
const combatLinks = [['앞줄','◎','연결'],['중앙','◎','연결'],['뒷줄','◎','연결']];
const combatFan = ['바람개비','✣','돌리기'];
const combatLabels = [
  [['무대 불빛','✦','유인'],['객석 불빛','✦','유인']], combatLamps,
  [['첫 물길','≈','해빙'],['끝 물길','≈','해빙']], [['씨앗','♧','줍기'],['봄의 땅','♧','심기']],
  [['첫 장','Ⅰ','닦기'],['둘째 장','Ⅱ','닦기'],['끝 장','Ⅲ','닦기']], [['앞 대본','◩','조사'],['뒤 대본','◪','조사']],
  [combatFan,['승강기','↑','탑승']], [combatFan,['출구','↑','집결']],
  [combatLinks[0],combatLinks[2]], combatLinks,
  [['해 표지','☀','뒤집기'],['달 표지','☾','뒤집기']], [['발자국','◆','부르기'],['간식','◇','유인'],['차원문','◈','안내']],
  [['첫 등','✦','점등'],['끝 등','✦','점등'],['객석 등','✦','점등']], combatLinks,
  [['이파리 자리','♧','신호'],['동료 자리','★','화답']]
];
const combatAttacks = [
  ['소음 돌진','heavy'],['그림자 소등','guard'],['결빙','heavy'],['해빙 경계','frost'],
  ['잉크 파도','illusion'],['배우의 환영','illusion'],['계단의 바람','attack'],['출구 돌풍','heavy'],
  ['혼선','guard'],['신호 단절','relay'],['좌우 반전','reverse'],['차원 교대','reverse'],
  ['객석 소등','heavy'],['메아리 단절','relay'],['마지막 박자','heavy']
];
const combatProtected = board => [1,9,12,13].includes(board);
function combatThreats(state) {
  const f=state.battle.field, board=tacticalBoard(state);
  if (f.silence || !combatProtected(board)) return [];
  if (f.stage) return board===9 ? [0,1,2] : [];
  return board===9 ? [f.strike,(f.strike+1)%3] : [f.strike];
}

// Only the turn and stages settled on the enemy turn may raise power. Using
// the last action to pick up a seed must not cause an unannounced lethal hit.
function combatRetaliation(state) {
  if (state.help) return false;
  const b=state.battle, f=b.field;
  switch (tacticalBoard(state)) {
    case 3: return b.turn>0;
    case 5: return f.stage===1;
    case 7: return b.turn%2===1;
    case 9: return f.stage===1;
    case 11: return b.turn%2===1;
    case 14: return b.turn>0;
    default: return false;
  }
}

function combatZone(state) {
  const b=state.battle, f=b.field, board=tacticalBoard(state), turn=b.turn;
  if (f.silence) return [];
  const sites=tacticalSites(state), danger=[], retaliation=combatRetaliation(state);
  const threatened=combatThreats(state);
  for (let y=0;y<TACTIC_ROWS;y++) for (let x=0;x<TACTIC_COLS;x++) {
    if (tacticalTerrain(state,x,y)==='#') continue;
    let hit;
    if (threatened.length) hit=threatened.some(i => sites[i].y===y);
    else if (board===3) hit=(y+turn)%3===0;
    else if (board===10 || board===11) hit=(x+y+turn)%2===0;
    else if (board===6 || board===7) hit=x%3===(turn+2)%3 || (retaliation && x>=4);
    else if (board===5 || board===14) hit=(x+y+turn)%3===1;
    else if (board===4 || board===8) hit=Math.abs(x-((turn+2)%7))<=1;
    else hit=y===(3+turn*5)%6;
    if (hit) danger.push({x,y});
  }
  return danger;
}
function combatShield(state) {
  const f=state.battle.field, sites=tacticalSites(state);
  return state.talent==='guard' && combatThreats(state).some(i => f.lit.includes(i) && combatDistance(f.allies[0],sites[i])<=1);
}
function combatSafe(state, i) {
  const f=state.battle.field, site=tacticalSites(state)[i];
  return f.allies.some(u=>combatDistance(u,site)===0 || (combatDistance(u,site)===1 &&
    (f.guard>0 || (state.talent==='guard' && u.id==='hero'))));
}
function combatBlow(state, danger, power) {
  const b=state.battle, f=b.field;
  if (f.silence) return 0;
  // One shared health bar. Grouping in the warning stripe risks multiple hits,
  // but empty stripes still leave a small, blockable shock wave.
  const hits=f.allies.filter(u=>danger.some(p=>combatDistance(u,p)===0));
  const targets=hits.length ? hits : f.allies;
  const cover=targets.reduce((n,u)=>n+(tacticalTerrain(state,u.x,u.y)==='+' ? .65 : 1),0)/targets.length;
  const factor=(hits.length ? 1 + (hits.length-1)*.45 : .45) * (1-f.guard) * cover *
    (combatShield(state) ? .65 : 1) * (b.hp<=b.maxHp/2 ? .6 : 1) * (f.echo?.hp===0 ? .75 : 1);
  return Math.round(power*factor);
}
function combatRemainingHp(state,damage) {
  const hp=state.player.hp-damage;
  if (hp<=0) return 0;
  const shieldHeal=state.upgrades.length>=2 && combatShield(state) ? 8 : 0;
  return Math.min(state.player.maxHp,hp+shieldHeal+(state.help ? 5 : 0));
}

export function combatIntent(state) {
  if (!state.battle) return null;
  const b=state.battle, f=b.field, board=tacticalBoard(state);
  const [title,kind]=combatAttacks[board], danger=combatZone(state);
  const retaliation=combatRetaliation(state);
  const power=f.silence ? 0 : Math.round(b.attack * (kind==='heavy' ? 1.45 : 1.12) * (state.help ? .6 : retaliation ? 1.85 : 1));
  const damage=combatBlow(state,danger,power);
  const threats=combatThreats(state);
  let text='빗금 칸을 피하거나 엄폐하세요.';
  if (threats.length) text=threats.map(i=>combatLabels[board][i][0]+(combatSafe(state,i)?' 방어 중':' 위험')).join(' · ')+' / 위에 서거나 옆에서 방어';
  else if (board===3 || board===11) text='위험 칸은 방어 후 조작하거나 다음 턴을 기다리세요.';
  else if (board===6 || board===7) text='빗금 칸에서 오른쪽 한 칸 이동 · 방어로 버티기';
  else if (board===5 && f.echo?.hp) text='잔향이 남아 있으면 본체를 드러낼 수 없어요.';
  else if (board===8) text='같은 기술을 반복하면 위력이 줄어요.';
  if (board===9 || board===13) text+=' · 먼 곳은 방어 시 응원 2로 복구';
  if (f.silence) text='이번 공격과 장치 방해가 취소됐어요.';
  return {kind,name:f.silence ? '행동 취소' : (retaliation ? '반격 · ' : '')+title,text,power,danger,damage,phase:b.phase,phaseName:FINALE.phases[b.phase]};
}

export function combatObjective(state) {
  if (!state.battle) return '';
  const b=state.battle, f=b.field, n=f.lit.length;
  const sites=tacticalSites(state), board=tacticalBoard(state), left=Math.max(0,b.hp-Math.floor(b.maxHp/2));
  const halfway=label=>n<2 ? `${label} ${n}/2 · 상대 기세 절반까지 낮추기` : `${left} 피해를 더 줘 기세를 꺾으세요`;
  const protect=f.stage ? '응원 2로 본체 공격 또는 첫 불빛!' : `조명 2개를 한 턴 지키세요 · ${n}/3`;
  const link=`중계기 3곳 연결 후 한 턴 지키기 · ${n}/3`;
  const gate=combatCell(sites[1]);
  return [
    f.stage ? '불빛에 온 요정을 공격하세요' : n ? (state.routes[0]===1 && !f.bell ? '돌진을 막으세요 · 방어 또는 종' : '돌진을 방어하세요') : '두 불빛 중 하나를 켜 요정을 부르세요',
    protect, halfway('물길 열기'),
    f.carrier ? `${combatName(f.carrier)}로 ${gate}에 씨앗 심기` : '씨앗을 주워 봄의 땅으로 가세요',
    b.turn===0 && n===2 ? '끝 장이 마르는 동안 방어하세요' : `세 장의 잉크를 닦으세요 · ${n}/3`,
    n<2 ? `대본 단서 찾기 · ${n}/2` : f.echo?.hp ? '잔향을 선택해 환영을 깨세요' : !f.stage ? '다음 턴에 본체가 드러나요 · 응원 기회!' :
      f.stage===2 || state.help ? '드러난 본체를 공격하세요' : left ? `반격에 주의 · 본체에 ${left} 피해 더 주기` : '다음 턴에 마무리! 반격을 막으세요',
    f.stage ? '승강기에 탑승하세요' : n ? '돌풍이 지나면 승강기가 도착해요' : '바람개비를 돌려 승강기를 부르세요',
    n ? `${gate} 출구에 한 명씩 집결 · ${f.boarded.length}/${f.allies.length}` : '바람개비를 돌려 출구를 여세요',
    halfway('중계기 연결'), f.stage ? `신호 폭주! 세 곳을 한 번 더 지키세요 · ${n}/3` : link,
    n<2 ? `표지판을 뒤집으세요 · ${n}/2` : '반전이 풀린 경비를 공격하세요',
    f.stage ? '고양이가 따라오고 있어요 · 이번 턴을 지키세요' : ['발자국을 찾아 고양이 부르기','안전할 때 간식으로 유인하기','차원문으로 고양이 안내하기'][n],
    protect, link,
    n<2 ? `각자 자리에서 신호 보내기 · ${n}/2` : left>0 ? `기세 절반까지 ${left} 피해 · 연속 공격으로 마무리!` : f.combo ? '다른 아군으로 본체를 공격해 합동 마무리!' : '한 턴에 두 명이 본체를 연속 공격하세요'
  ][board] || '마지막 앙코르';
}

function combatLock(state,index) {
  const f=state.battle.field, board=tacticalBoard(state);
  if (board===3 && index===1 && f.active!==f.carrier) return f.carrier ? combatName(f.carrier)+'의 차례에 심으세요.' : '씨앗부터 주워 주세요.';
  if (board===4 && index===2 && state.battle.turn===0) return '첫 턴이 지나면 잉크가 말라요.';
  if (board===11 && f.stage) return '다음 턴에 다시 불러 주세요.';
  if (board===6 && index===1 && f.lit.length && !f.stage) return '첫 돌풍 뒤에 탑승하세요.';
  if ((board===6 || board===7 || board===11) && index && !f.lit.includes(index-1)) return combatLabels[board][index-1][0]+' 먼저';
  if (board===14 && f.allies.length>1 && (index===0)!==(f.active==='hero')) return index===0 ? '이파리 차례에 신호' : '동료 차례에 화답';
  if ((board===3 || board===11) && index && !f.guard && combatZone(state).some(p=>!combatDistance(p,tacticalSites(state)[index]))) return '위험! 방어 후 또는 다음 턴';
  return '';
}
function combatReach(state,index) {
  // The lift has a two-cell boarding platform so an ally at the corner
  // cannot seal the only approach for the last traveller.
  if (tacticalBoard(state)===7 && index===1) return 2;
  const physical=(tacticalBoard(state)===3 || tacticalBoard(state)===14 || ([6,7].includes(tacticalBoard(state)) && index===1));
  return !physical && state.battle.field.active==='viichan' ? 3 : 1;
}
export function combatDevices(state) {
  if (!state.battle) return [];
  const f=state.battle.field, board=tacticalBoard(state), active=tacticalActive(state);
  const threats=combatThreats(state);
  const result=tacticalSites(state).map((point,i)=>{
    const [name,icon,action]=combatLabels[board][i];
    const done=board===7 && i===1 ? f.boarded.includes(active.id) : f.lit.includes(i);
    const lock=combatLock(state,i), range=combatReach(state,i);
    const near=combatDistance(active,point)<=range, threatened=threats.includes(i);
    const protect=done && threatened && !combatSafe(state,i);
    const approachPoint=protect || (!done && !near && !lock) ? tacticalStep(state,point,protect ? 0 : range) : null;
    const ready=!done && near && !lock;
    const hint=done ? threatened ? '위에 서거나 바로 옆에서 방어' : '완료' : lock || (near ? action : `${combatCell(point)}에서 ${range}칸 이내`);
    return {id:'site-'+i,...point,name,icon,action,done,ready,approach:Boolean(approachPoint),approachPoint,threatened,hint};
  });
  if (state.chapter===0 && state.routes?.[0]===1) result.push({id:'bell',x:-1,y:-1,name:'종',icon:'♪',action:'종 울리기',
    done:f.bell,ready:!f.bell&&!f.silence,approach:false,approachPoint:null,threatened:false,hint:f.bell?'사용 완료':'이번 적 행동 취소 · 한 번'});
  return result;
}
export function combatSupports(state) {
  const f=state.battle?.field;
  const group=f?.allies.map(u=>u.id) || state.party || [];
  const inRange=!f || Boolean(tacticalApproach(state,4));
  return state.met.filter(id=>!f || f.active===id || !group.includes(id)).map(id=>{
    const guest=!group.includes(id), m=MEMBERS[id];
    const available=(inRange || id==='ine') && state.player.focus>=m.skill.cost && !(guest && f?.guest) && !(id==='gosegu' && f?.cooldown);
    return {...m,guest,available,usedInFinal:state.finalContributions.includes(id)};
  });
}

// Damage of a basic hit and its hover preview share this formula, including
// the square the actor reaches automatically and the next ally's combo.
function combatHit(state,move='attack') {
  const b=state.battle, f=b.field, target=tacticalTarget(state), board=tacticalBoard(state);
  const ratios={attack:1,jingburger:2.3,jururu:target.id==='echo' ? 3.4 : 1.7,lilpa:.9,viichan:2.1,gosegu:1.4};
  let amount=state.player.attack*ratios[move];
  if (b.counter) amount*=1.8;
  if (b.exposed) amount*=1.35;
  if (f.combo) amount*=state.upgrades.length>=3 ? 1.8 : 1.2;
  if (f.relay && f.active!=='hero') amount*=1.35;
  if (tacticalFlank(state)) amount*=1.35;
  if (board===8 && b.previousMove===move) amount*=.55;
  if ([1,4,5,10,11].includes(board) && !f.stage && !b.exposed && f.lit.length<2 &&
      !['jingburger','jururu','gosegu'].includes(move)) amount*=.65;
  if (state.help) amount*=1.2;
  // A friendly trial ends by resolving the situation. Depleting the last
  // point of resolve cannot bypass a puzzle, a rescue, or a protection turn.
  return Math.min(target.id==='echo' ? target.hp : b.hp-1,Math.max(1,Math.round(amount)));
}

function combatPosition(state,point) {
  const f=state.battle.field;
  const allies=f.allies.map(u=>u.id===f.active ? {...u,x:point.x,y:point.y} : u);
  return {...state,battle:{...state.battle,field:{...f,allies,moved:[...f.moved,f.active]}}};
}
export function combatPreview(state,point=null) {
  const next=point ? combatPosition(state,point) : state, active=tacticalActive(next);
  const {damage}=combatIntent(next);
  const dest=tacticalApproach(next,tacticalRange(active));
  const shot=dest?.cost ? combatPosition(next,dest) : next;
  const near=combatDevices(next).filter(d=>d.ready && d.id!=='bell');
  const cover=tacticalTerrain(next,active.x,active.y)==='+';
  return {damage,hp:combatRemainingHp(next,damage),cover,flank:tacticalFlank(shot),
    hint:near.map(d=>d.name+' '+d.action).join(' · ') || (combatShield(next) ? '앞줄의 약속' : next.battle.hp===1 ? '기세가 꺾였어요 · 전장 목표를 확인하세요' : ''),
    attack:dest ? combatHit(shot) : null};
}

function combatCredit(state,id) {
  if (!state.met.includes(id)) return;
  if (!state.highlights.includes(id)) state.highlights.push(id);
  if (state.chapter===6 && !state.finalContributions.includes(id)) state.finalContributions.push(id);
}
function combatWin(state) {
  const b=state.battle;
  if (state.chapter===6 && b.phase<2) {
    startCombat(state,FINALE.encounter,b.phase+1);
    combatHeal(state,Math.round(state.player.maxHp*.4));
    combatFocus(state,3);
    combatLog(state,FINALE.phases[b.phase+1]+' 시작 · 여기부터 다시 도전할 수 있어요.');
    return;
  }
  state.defeated.push(b.id); state.stats.battles++;
  combatHeal(state,24); combatFocus(state,2);
  if (state.chapter===6) {
    b.hp=0; state.mode='ending';
    combatLog(state,'합동 앙코르 성공! 이제 객석으로 돌아갈 시간이에요.');
  } else {
    state.mode='explore'; state.battle=null; state.checkpoint=null;
    combatLog(state,`${b.name}의 길이 열렸어요. 체력 24와 응원 2 회복!`);
  }
}

function combatDone(state,leaderHit,light,combo) {
  const b=state.battle, f=b.field, board=tacticalBoard(state), n=f.lit.length;
  switch (board) {
    case 0: return f.stage && leaderHit;
    case 1: case 12: return f.stage && leaderHit && light;
    case 2: case 8: return n===2 && b.hp<=b.maxHp/2;
    case 3: case 6: return n===2;
    case 4: case 11: return n===3;
    case 5: return (f.stage===2 || (state.help && f.stage)) && leaderHit;
    case 7: return f.boarded.length===f.allies.length;
    case 10: return n===2 && leaderHit;
    case 14: return n===2 && leaderHit && b.hp<=b.maxHp/2 && (combo || f.allies.length===1);
    default: return false;
  }
}

function combatLure(state,point) {
  const f=state.battle.field;
  const occupied=tacticalUnits(state).filter(u=>u.id!=='leader');
  const dest=[point,{x:point.x+1,y:point.y},{x:point.x-1,y:point.y},{x:point.x,y:point.y+1},{x:point.x,y:point.y-1}]
    .find(p=>tacticalTerrain(state,p.x,p.y)!=='#' && !occupied.some(u=>!combatDistance(p,u)));
  if (dest) Object.assign(f.leader,{x:dest.x,y:dest.y});
}

function combatOperate(state,d) {
  const b=state.battle, f=b.field, board=tacticalBoard(state);
  if (d.id==='bell') {
    f.bell=true; f.silence=true;
    combatLog(state,'딸랑! 종소리가 이번 예고를 끊었어요.');
    return;
  }
  const i=Number(d.id.slice(5));
  if (board===7 && i===1) f.boarded.push(f.active);
  else f.lit.push(i);
  if (board===3 && i===0) f.carrier=f.active;
  if (board===11 && !state.help) f.stage=1;
  if (board===0 || board===11) combatLure(state,d);
  if (board===5 && f.lit.length===2 && f.echo.hp) f.target='echo';
  if (board===14) f.target='leader';
  combatFocus(state,1);
  combatLog(state,`${combatName(f.active)} · ${d.name} ${d.action}!`);
}

function combatStrike(state,move,dest) {
  const b=state.battle, f=b.field, target=tacticalTarget(state);
  if (dest?.cost) tacticalCommand(state,{command:'move',x:dest.x,y:dest.y});
  const amount=combatHit(state,move);
  const leader=target.id==='leader';
  const name=move==='attack' ? combatName(f.active)+'의 공격' : MEMBERS[move].skill.name;
  if (leader) {
    const half=b.maxHp/2;
    if ((b.hp>half && b.hp-amount<=half) || (b.hp>1 && b.hp-amount===1)) {
      f.silence=true;
      combatLog(state,'기세가 꺾여 이번 예고가 취소됐어요.');
    }
    b.hp-=amount;
  } else {
    target.hp-=amount;
    if (!target.hp) {
      f.target='leader'; f.silence=true;
      combatLog(state,'잔향 소멸! 이번 공격을 취소하고 앞으로 받는 피해가 줄어요.');
    }
  }
  b.counter=move==='lilpa';
  b.exposed=move==='jingburger' ? 2 : Math.max(0,b.exposed-1);
  if (move==='lilpa') f.guard=.85;
  if (move==='viichan') combatFocus(state,1);
  if (move==='gosegu') { f.silence=true; f.cooldown=2; }
  if (move==='attack') combatFocus(state,1);
  combatLog(state,`${f.combo?'연계! ':''}${name} · ${leader?b.name:'잔향'} −${amount}`);
  return leader;
}

function combatGust(state,danger) {
  const f=state.battle.field;
  if (f.guard || f.silence) return;
  for (const u of [...f.allies].sort((a,b)=>b.x-a.x)) {
    if (f.boarded.includes(u.id) || !danger.some(p=>!combatDistance(p,u))) continue;
    if (tacticalTerrain(state,u.x+1,u.y)==='#' || tacticalUnits(state).some(p=>p.x===u.x+1 && p.y===u.y)) continue;
    u.x++;
    combatLog(state,combatName(u.id)+'에게 순풍! 오른쪽 한 칸 이동.');
  }
}
function combatEnemyTurn(state) {
  const b=state.battle, f=b.field, board=tacticalBoard(state);
  const {damage,danger,name}=combatIntent(state);
  const shield=combatShield(state);
  state.stats.turns++;
  state.player.hp=combatRemainingHp(state,damage);
  combatLog(state,`${name} · 일행 체력 −${damage}`);
  if (!state.player.hp) {
    state.mode='defeat'; state.failures++;
    combatLog(state,'잠시 쉬었다가 이 전투부터 다시 도전해 보세요.');
    return;
  }
  if (shield) {
    combatLog(state,'앞줄의 약속 · 이파리가 장치를 지켰어요.'+(state.upgrades.length>=2?' 체력 +8':''));
  }
  for (const i of combatThreats(state)) {
    if (!f.lit.includes(i) || combatSafe(state,i)) continue;
    if ((board===9 || board===13) && f.guard && state.player.focus>=2) {
      combatFocus(state,-2);
      combatLog(state,combatLabels[board][i][0]+' 원격 복구 · 응원 −2');
      continue;
    }
    f.lit=f.lit.filter(j=>j!==i);
    combatLog(state,combatLabels[board][i][0]+' 연결이 끊어졌어요. 다시 켤 수 있어요.');
  }
  if (board===6 || board===7) combatGust(state,danger);
  // Resolve the warned strike before closing the distance. A moving foe
  // changes the next approach and opportunities to flank, never this preview.
  if (!f.silence && [2,8,10].includes(board)) advanceTacticalEnemy(state,f.leader);
  if (!f.silence && f.echo?.hp && [5,14].includes(board)) advanceTacticalEnemy(state,f.echo);
  if ((board===0 || board===6) && f.lit.length) f.stage=1;
  if (board===5 && f.lit.length===2 && !f.echo.hp) {
    if (!f.stage) { f.stage=1; b.exposed=2; }
    else if (b.hp<=b.maxHp/2) f.stage=2;
  }
  if (board===11) f.stage=0;
  if ((board===9 || board===13) && f.lit.length===3) {
    if (board===13 || state.help || f.stage) { combatWin(state); return; }
    f.stage=1;
    combatLog(state,'세 곳에 신호가 한꺼번에 몰렸어요! 방어로 마지막 파동을 넘기세요.');
  }
  if ((board===1 || board===12) && f.lit.length>=2 && !f.stage) {
    f.stage=1; f.target='leader'; b.exposed=2;
    combatLog(state,'조명이 막을 걷었어요! 응원 2를 모아 본체를 공격하세요.');
  }
  b.turn++;
  const count=tacticalSites(state).length;
  // Lock the next warning now, not while the player is moving or relighting.
  f.strike=Array.from({length:count},(_,i)=>(f.strike+i+1)%count).find(i=>f.lit.includes(i)) ?? b.turn%count;
  f.active='hero'; f.moved=[]; f.acted=[]; f.guard=0;
  f.silence=false; f.combo=false; f.cooldown=Math.max(0,f.cooldown-1);
}

export function combatAction(state,action) {
  if (state.mode!=='battle' || !state.battle) return;
  const b=state.battle, f=b.field, active=tacticalActive(state);
  if (action.type==='tactic' && !['use','approach'].includes(action.command)) {
    tacticalCommand(state,action); return;
  }
  if (action.type==='battle' && action.move==='end') { combatEnemyTurn(state); return; }
  const device=action.type==='tactic' && combatDevices(state).find(d=>d.id===action.id);
  if (action.type==='tactic' && !device) return;
  if (device && action.command==='approach') {
    if (device.approachPoint) tacticalCommand(state,{command:'move',...device.approachPoint});
    return;
  }
  if (device && !device.ready) return;
  const support=action.type==='support' && combatSupports(state).find(m=>m.id===action.id);
  if (action.type==='support' && !support?.available) return;
  if (!support && !device && (action.type!=='battle' || !['attack','defend','cheer'].includes(action.move))) return;
  const move=support?.id || (device ? 'cheer' : action.move);
  const strike=!['cheer','defend','ine'].includes(move);
  const dest=strike && tacticalApproach(state,support ? 4 : tacticalRange(active));
  if (strike && !dest) { combatLog(state,'사거리 밖이에요. 가까이 이동하거나 다른 표적을 골라 주세요.'); return; }
  const combo=f.combo, focus=state.player.focus;
  const light=move==='jingburger' || (move==='attack' && focus>=2);
  if (support) {
    if (support.guest) f.guest=true;
    combatFocus(state,-support.skill.cost);
    combatCredit(state,support.id);
  }
  combatCredit(state,active.id);
  let leaderHit=false;
  if (device) combatOperate(state,device);
  else if (strike) leaderHit=combatStrike(state,move,dest);
  else if (move==='ine') {
    const healed=Math.round(state.player.maxHp*.36);
    combatHeal(state,healed); f.guard=Math.max(.45,f.guard);
    combatLog(state,`봄의 숨 · 체력 +${healed} 및 피해 감소`);
  } else if (move==='defend') {
    f.guard=Math.max(f.guard,.76); combatFocus(state,2);
    combatLog(state,combatName(active.id)+'의 방어 · 이번 피해 76% 감소');
  } else {
    combatFocus(state,3+state.upgrades.filter(u=>u==='bond').length);
    combatHeal(state,5); combatLog(state,combatName(active.id)+'의 응원 · 체력 +5');
  }
  if (active.id!=='hero') f.relay=false;
  else if (state.talent==='relay' && move==='cheer') f.relay=true;
  b.previousMove=move; b.lastMove=move; f.combo=leaderHit;
  if (combatDone(state,leaderHit,light,combo)) {
    if ([1,12].includes(tacticalBoard(state)) && move==='attack') state.player.focus=focus-2;
    combatWin(state);
    return;
  }
  const next=f.allies.find(u=>u.id!==active.id && !f.acted.includes(u.id));
  if (next) { f.acted.push(active.id); f.active=next.id; }
  else combatEnemyTurn(state);
}
