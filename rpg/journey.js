import { CHAPTERS } from './content.js';

// Only fictional encounters leave a stamp. Dated archive entries remain independent.
const journeyStamps = [
  [
    ['마이크 선', '조명실 뒷길의 조정석에서 요정을 달래요. 그림자 가까이서 표식과 함께 출발해요.', '첫 마이크를 타고 마지막 줄에서 “잘 들려요!”가 돌아왔다.'],
    ['울림종', '객석 중앙에 길이 나요. 첫 장 전투마다 한 번, 종으로 적의 예고를 취소해요.', '손을 펴자 종이 한 번 울렸다. 첫 줄부터 객석 끝까지 빛이 따라왔다.']
  ],
  [
    ['서리꽃', '얼음길로 건너가요. 수호자 앞에서는 북쪽 밭에 씨앗을 심어요.', '서리꽃 한 송이가 얼음 밑에서 올라왔다. 그 안에 봄빛이 갇혀 있었다.'],
    ['꽃등', '꽃등이 물레 쪽 길을 열어요. 씨앗을 심을 곳은 남쪽 밭이에요.', '낮은 물길을 따라 띄운 꽃등이 내 발치까지 흘러왔다.']
  ],
  [
    ['말풍선', '소리가 밴 원고로 가는 길이 열려요. 배우의 첫 단서를 얻어요.', '맨 뒤에서 들려오는 박수에 맞춰 빈 말풍선이 하나씩 찼다.'],
    ['책갈피', '책 뒷면을 가로지르는 길이 열려요. 배우의 두 번째 단서를 얻어요.', '원고를 뒤집자 종이배가 한 척 떠올랐다. 이번에는 내가 쓴 이야기를 싣고.']
  ],
  [
    ['열린 문', '바람을 막고 위쪽 통로를 열어요. 파수꾼을 지나 북쪽 출구로 모여요.', '어깨를 대고 밀었던 문이 활짝 열렸다. 바깥 공기가 객석까지 밀려왔다.'],
    ['손짓', '아래쪽 발판을 불러요. 동료들과 남쪽 출구에 모이면 문이 열려요.', '세 번째 손짓에 맞춰 객석 전체가 함께 일어섰다.']
  ],
  [
    ['두 번의 박수', '앞줄에 불을 밝혀요. 신호를 지킬 때 앞줄에서 출발해요.', '짝, 짝. 맨 앞줄에서 보낸 두 번의 박수가 돔을 한 바퀴 돌아왔다.'],
    ['떨림줄', '마지막 줄까지 지름길이 열려요. 신호를 지킬 때 뒷줄에서 출발해요.', '마지막 줄의 응원봉 하나가 무대 위 현과 똑같이 떨렸다.']
  ],
  [
    ['승차권', '표 뒷면의 지름길을 찾아요. 고양이를 북쪽 출구로 이끌어요.', '표 뒷면의 선들이 한 점으로 모였다. 손가락으로 짚어 보니 내 자리였다.'],
    ['발자국', '벽 아래 샛길이 보여요. 고양이를 남쪽 출구로 이끌어요.', '발밑에 수염이 스쳤다. 고양이가 내 의자를 찾아 먼저 앉아 있었다.']
  ]
];

export function journeyRoute(chapterIndex, route) {
  const stamp = journeyStamps[chapterIndex]?.[route];
  if (!stamp) return null;
  return { stamp: stamp[0], effect: stamp[1], ending: stamp[2] };
}

// At the next meeting the new companion notices something the player actually did.
// Keep the question and its immediate answer intact for replays and old saves.
const journeyEchoes = [
  ['얼음 밑에서 네 목소리가 돌아오네. 저 선을 따라가 봐. 숲을 가로지르는 얼음길이 보여.', '딸랑! 어제 무대에서 울리던 종이네. 같은 박자로 걸으면 얼음 다리도 거뜬해.'],
  ['책 모서리에 서리꽃이 피었어. 이거, 네가 북쪽 밭에서 가져온 거지?', '잠깐, 페이지 사이로 꽃등이 흘러가잖아! 책 속에 강까지 그려질 줄은 몰랐네.'],
  ['문 안쪽에서 말풍선이 툭 튀어나왔어. 귀를 대면 밖에서 기다리는 사람들이 들려.', '문 사이에 낀 책갈피가 펄럭이지? 바람이 나가는 방향이야.'],
  ['문을 잡아 준 덕에 이쪽까지 소리가 들렸어. 이번엔 우리가 이어 볼까?', '손짓 하나에 다 같이 밀었다며? 여기서도 그 박자가 필요해.'],
  ['짝, 짝. 네가 박수 치면 고양이가 두 걸음씩 걷네. 너희 벌써 친해진 거야?', '뒷줄에서 당긴 줄에 뭐가 걸려 왔어. 어라, 고양이 목걸이잖아!']
];

export function journeyIntro(state, lines) {
  const copy = [...lines];
  const echo = journeyEchoes[state.chapter - 1]?.[state.routes?.[state.chapter - 1]];
  if (echo) copy[1] = echo + ' ' + copy[1];
  return copy;
}

export function journeyOutro(state, lines) {
  const copy = [...lines], c = CHAPTERS[state.chapter];
  const stamp = journeyRoute(state.chapter, state.routes?.[state.chapter]);
  const q = state.quest;
  if (state.bypassed?.includes(c.encounters[0].id)) {
    copy.push(state.chapter === 0 ? '아까 조정석에서 달래 준 요정이 맨 앞에 와서 앉았네. 이제 소리를 무서워하지 않아.' : '종이배가 잉크를 싣고 간 자리 좀 봐. 이제 누구든 이 길을 지날 수 있어.');
  }
  if (state.chapter === 0 && q?.note) copy.push('그 쪽지에 그려진 자리가 비어 있네. 책등 광장에 가거든 빈 말풍선에 답장을 남겨 줘.');
  if (state.chapter === 2 && q?.reply != null) copy.push('네가 쓴 “' + journeyLetters[q.reply] + '” 그 말, 환승역으로 가는 종이배에 실어 보냈어.');
  if (state.chapter === 4 && q?.guest) copy.push('네가 길을 알려 준 사람이 앙코르에서 옆자리 하나를 맡아 뒀대.');
  if (stamp) copy.push('티켓을 봐. 방금 걸어온 길이 ‘' + stamp.stamp + '’ 모양으로 찍혔어.');
  return copy;
}

const journeyLetters = ['첫 줄에서 기다릴게요.', '맨 뒤에서도 손을 흔들어 줘요.'];
export function journeyQuest(state) {
  const q = state.quest;
  const mailbox = state.chapter === 6 ? '마지막 객석의 우편함' : '무대 앞 쉼터의 우편함';
  if (q?.guest) return '옆자리의 약속 · “' + journeyLetters[q.reply] + '” 답장을 든 관객과 마지막 객석에서 만나요.';
  if (!q?.note && state.chapter > 0) return '티켓의 골목에 남겨진 쪽지를 ' + mailbox + '에서 찾아보세요.';
  if (q?.note && q.reply === null && state.chapter > 2) return '객석 배치도 · ' + mailbox + '에서 빈 말풍선을 꺼내 답장을 남겨 보세요.';
  if (q?.reply != null && state.chapter > 4) return '보낸 답장 · “' + journeyLetters[q.reply] + '” ' + mailbox + '에서 멀리서 온 표를 찾아보세요.';
  if (q?.reply != null) return '보낸 답장 · “' + journeyLetters[q.reply] + '” 5장 빛의 환승역에서 멀리서 온 표를 찾아보세요.';
  if (q?.note) return '객석 배치도 · 3장 책등 광장의 빈 말풍선에 답장을 남겨 보세요.';
  return '1장 티켓의 골목에 누군가 두고 간 쪽지가 있어요. 놓친 편지는 무대 앞 쉼터의 우편함에서 찾을 수 있어요.';
}

export function journeyEnding(state) {
  const q = state.quest;
  if (q?.guest) return '“' + journeyLetters[q.reply] + '” 옆자리에서 누군가 내 글씨를 펼쳐 보였다. “길을 헤맬까 봐 그날 일찍 왔는데, 오늘은 당신 자리를 맡으려고 일찍 왔어요.”';
  if (q?.reply != null) return '“' + journeyLetters[q.reply] + '” 내가 쓴 한 줄이 무대 위 말풍선에 떠올랐다. 객석 저편에서 손 하나가 높이 올라왔다.';
  if (q?.note) return '쪽지 아래 그려진 객석에 이파리가 작은 별을 그렸다. 다음에 길을 잃는 사람이 한눈에 찾을 수 있게.';
  return '검표원이 티켓을 돌려주며 물었다. “이제 알겠지, 누가 초대했는지?” 여섯 불빛이 내 쪽을 향했다.';
}

export function journeyObjective(state) {
  const c = CHAPTERS[state.chapter], route = state.routes?.[state.chapter];
  if (!c || !state.met.includes(c.member)) return '';
  if (state.room === 0 && route != null) {
    return journeyRoute(state.chapter, route).stamp + ' 길을 따라 ‘' + c.locations[1] + '’ 문을 지나세요.';
  }
  if (state.room !== 1 || state.defeated.includes(c.encounters[0].id) || !state.solved.includes(c.id)) return '';
  if (state.chapter === 0 && route === 0) return '뒷길의 조정석으로 소음을 줄이거나 소음 요정에게 직접 도전하세요.';
  if (state.chapter === 2) return state.memories.includes(c.id + '-1') ? '조사대에서 종이배와 두 거리의 목격담을 맞추거나 잉크 번짐에 도전하세요.' : '접힌 종이배를 조사해 싸움을 피하거나 잉크 번짐에 도전하세요.';
  return '';
}

// Each pair of horizontal runs is an alternative connection between two existing
// branches of the map. No valid tile from an earlier save is ever removed.
const journeyPaths = [
  [[[3,8,12],[5,8,12]], [[1,3,9],[5,3,11]], [[2,6,10],[5,4,10]]],
  [[[2,4,11],[5,8,12]], [[2,5,8],[6,4,10]], [[3,5,9],[6,5,10]]],
  [[[3,8,12],[4,4,6]], [[1,4,9],[6,4,10]], [[2,6,10],[4,6,9]]],
  [[[3,8,12],[5,8,12]], [[2,5,8],[6,4,10]], [[3,7,9],[5,4,7]]],
  [[[3,8,12],[4,9,11]], [[2,5,8],[6,4,10]], [[3,5,9],[4,5,8]]],
  [[[3,8,12],[5,10,12]], [[2,5,8],[6,4,10]], [[3,5,7],[5,7,9]]]
];

function journeyOpen(scene, [y, from, to]) {
  const row = [...scene.tiles[y]];
  for (let x = from; x <= to; x++) {
    row[x] = '.';
    scene.journey.trail.push({ x, y });
  }
  scene.tiles[y] = row.join('');
}
function journeyObject(scene, id, name, x, y, art, description, done = false) {
  scene.objects.push({ id, type: 'journey', name, x, y, art, icon: '✧', description, done });
}

const journeyRestMail = [[7,3],[3,4],[6,2],[7,3],[4,6],[7,3],[7,5]];
const journeyRestored = [
  '세 조명이 객석 끝을 비춘다. 그림자 뒤로 작은 관객들이 하나씩 일어선다.',
  '두 계절의 물길이 만났다. 얼음 너머 처음 심은 씨앗이 꽃을 피웠다.',
  '종이배가 기슭에 닿았다. 어제 빈칸이었던 극장 벽에 말풍선이 가득 찼다.',
  '무대가 바깥 공기를 만났다. 승강기 아래로 다시 객석까지 가는 길이 보인다.',
  '응원이 돔을 한 바퀴 돌아 출발한 줄을 비춘다. 이제 혼자 깜박이는 불빛은 없다.',
  '고양이가 마지막 표지판을 툭 쳤다. 화살표가 돌아간 자리에 내 좌석 번호가 남았다.'
];

export function journeyScene(state, scene) {
  const { chapter: i, room } = state, c = CHAPTERS[i], q = state.quest;
  const route = state.routes?.[i] ?? null;
  const solved = !!c && state.solved.includes(c.id);
  const cleared = !!c && state.defeated.includes(c.encounters[1].id);
  const done = !!c && state.defeated.includes(c.encounters[0].id);
  const memory = scene.objects.find(o => o.type === 'memory');
  scene.journey = { route, solved, cleared, trail: [], note: !!q?.note, reply: q?.reply ?? null, guest: !!q?.guest };
  if (c) {
    const p = state.puzzle[c.id];
    if (route !== null) {
      journeyOpen(scene, journeyPaths[i][room][route]);
      if (!room) scene.description = journeyRoute(i, route).effect;
    }
    if (i === 1 && room === 0 && state.routes?.[0] != null) {
      journeyOpen(scene, state.routes[0] === 0 ? [4,3,6] : [6,5,8]);
    }
    if (room === 1) {
      // Reversible spans are at least two steps from the switch that closes them.
      if (i === 1 && p.values[0] === 'winter') journeyOpen(scene, [4,4,6]);
      if (i === 2 && p.layer === 'story') journeyOpen(scene, [5,8,11]);
      if (i === 3 && p.wings[2]) journeyOpen(scene, [5,8,11]);
      if (i === 4 && p.values[2] === 'break') journeyOpen(scene, [4,3,6]);
      if (i === 5 && p.values[1] === 'right') journeyOpen(scene, [5,3,6]);
      if (solved) scene.description = c.puzzleResult;
      if (i === 0 && route === 0) {
        journeyObject(scene, 'console', '뒷길 조정석', 6, 1, 'console', '전원을 바꿔 소음 요정을 진정시킨다.', done);
        if (!done) scene.description = '마이크 선이 조정석까지 이어진다. 전원을 바꾸면 요정과 싸우지 않고도 지나갈 수 있다.';
      }
      if (i === 2) {
        const [x,y] = route === 1 ? [7,6] : [6,1];
        if (route === null) journeyOpen(scene, [1,4,9]);
        journeyObject(scene, 'desk', '원고 조사대', x, y, 'press', '종이배와 원고를 맞추어 잉크를 씻어 낸다.', done);
        if (!done) scene.description = '접힌 종이배를 찾아 두 거리의 페이지와 조사대에서 대조하면 잉크의 정체가 드러난다.';
      }
    }
    if (room === 2 && cleared) {
      journeyOpen(scene, [4,3,12]);
      scene.description = journeyRestored[i];
      if (i === 0 && q?.note) journeyObject(scene, 'seat', '빈 옆자리', 7, 4, 'seat', '쪽지의 좌석과 꼭 맞는 자리.');
    }
    if (room === 0 && memory && ((i === 0 && !q?.note) || (i === 2 && q?.note && q.reply === null) || (i === 4 && q?.reply != null && !q.guest))) {
      memory.quest = true;
    }
  } else if (q?.guest) {
    journeyObject(scene, 'guest', '옆자리 관객', 7, 5, 'guest', '멀리서 온 관객과 마지막 인사를 나눈다.');
  }

  // A separate mailbox leaves the bench free for healing and party management.
  if ((room === 2 || !c) && q && !q.guest) {
    const letter = !q.note ? '첫 관객의 쪽지' : i >= 2 && q.reply === null ? '빈 말풍선' : i >= 4 && q.reply != null ? '멀리서 온 표' : '';
    if (letter) journeyObject(scene, 'mail', '쉼터 우편함', ...journeyRestMail[i], 'mail', letter + ' · 놓친 편지를 여기서 이어 볼 수 있다.');
  }
  return scene;
}

function journeyTalk(speaker, ...lines) { return { speaker: speaker + ' · 창작 이야기', lines }; }
function journeySkip(state, c) {
  const id = c.encounters[0].id;
  if (state.defeated.includes(id)) return false;
  state.defeated.push(id);
  state.bypassed.push(id);
  return true;
}

export function journeyReply(state, id) {
  const q = state.quest;
  if (!q?.note || q.reply !== null || q.guest || state.chapter < 2 || !['front','back'].includes(id)) return null;
  q.reply = id === 'front' ? 0 : 1;
  return journeyTalk('빈 말풍선', '“' + journeyLetters[q.reply] + '” 한 글자씩 옮겨 적을 때마다 말풍선 가장자리가 밝아졌다.', '종이배가 답장을 싣고 빛의 환승역으로 떠났다. 멀리서 온 표를 가진 관객을 찾아보자.');
}

export function journeyInteract(state, obj) {
  const c = CHAPTERS[state.chapter], q = state.quest;
  if (obj.id === 'console' && state.chapter === 0 && state.room === 1 && state.routes[0] === 0) {
    if (!journeySkip(state, c)) return journeyTalk('뒷길 조정석', '잡음이 사라진 자리에 작고 고른 숨소리만 들린다.');
    return journeyTalk('뒷길 조정석', '한쪽 선이 스피커가 아니라 마이크로 돌아가고 있었다. 선을 뽑아 객석 쪽 전원에 꽂았다.', '“아, 이제 내 소리가 한 번만 들려!” 소음 요정이 귀를 막고 있던 두 손을 내렸다. 싸우지 않고도 길이 열렸다.');
  }
  if (obj.id === 'desk' && state.chapter === 2 && state.room === 1) {
    if (state.defeated.includes(c.encounters[0].id)) return journeyTalk('원고 조사대', '잉크가 걷혔다. 종이배의 작은 돛을 말려 두었다.');
    if (!state.memories.includes(c.id + '-1')) return journeyTalk('원고 조사대', '현실 거리 목격담에는 검은 돛이, 이야기 거리 목격담에는 하얀 돛이 그려져 있다. 접힌 종이배를 펼쳐 보면 알 수 있을까?');
    if (state.puzzle[c.id].sequence.length < 2 && !state.solved.includes(c.id)) return journeyTalk('원고 조사대', '종이배를 펴자 절반만 그려진 강이 나왔다. 두 겹 스위치와 페이지 보관함으로 현실의 이야기와 이야기 속 노래를 가져오자.');
    journeySkip(state, c);
    return journeyTalk('원고 조사대', state.routes[2] === 1 ? '원고를 뒤집었다. 앞면의 검은 돛과 뒷면의 하얀 돛이 한 장에서 겹쳤다.' : '종이배를 원고 위에 띄웠다. 두 거리에서 들려오던 반주가 정확히 포개졌다.', '누군가 남긴 먹물은 강을 그리던 잉크였다. 종이배를 따라 잉크가 흐르며 길이 깨끗해졌다. 싸우지 않아도 된다.');
  }
  if (!q) return null;
  if (obj.id === 'seat') return journeyTalk('빈 옆자리', '“첫 공연이라 길을 헤맬까 봐 일찍 왔어요.” 좌석도에 그려진 바로 그 의자다.', '누가 와도 길을 찾을 수 있게 종을 걸어 뒀다. 책등 광장의 빈 말풍선에 답장을 남기자.');
  if (obj.id === 'guest' && q.guest) return journeyTalk('옆자리 관객', '“' + journeyLetters[q.reply] + '”', '이 글씨 기억하세요? 제 표는 여기까지 오는 길만 알려 줬어요. 어느 쪽을 봐야 할지는 이 답장을 읽고 알았죠. 이 자리, 제가 지켜 둘게요.');
  const mail = obj.id === 'mail';
  if (!mail && (obj.type !== 'memory' || state.room !== 0)) return null;
  if (!q.note && (mail || state.chapter === 0)) {
    q.note = true;
    return journeyTalk('첫 관객의 쪽지', ...CHAPTERS[0].memories[0].lines, '좌석도를 티켓 뒷면에 끼워 두었다. 책등 광장에 도착하면 빈 말풍선에 답장을 남겨 보자.');
  }
  if (q.note && state.chapter >= 2 && q.reply === null && (mail || state.chapter === 2)) {
    return { ...journeyTalk('빈 말풍선', '첫 관객의 쪽지에 그려진 자리 둘이 나란히 비어 있다. 길을 잃은 사람에게 어떤 말을 건넬까?'), options: journeyLetters.map((label, i) => ({ id: i ? 'back' : 'front', label })) };
  }
  if (q.reply != null && !q.guest && state.chapter >= 4 && (mail || state.chapter === 4)) {
    q.guest = true;
    return journeyTalk('멀리서 온 표', '“' + journeyLetters[q.reply] + '” 낯선 관객이 내 글씨를 보여 준다. 여러 도시의 이름이 찍힌 표, 첫 공연의 좌석도까지 그대로다.', q.reply === 0 ? '객석 앞까지 걸어가 조명을 밝혀 주었다. 관객은 자기 옆자리에도 손수건을 펼쳤다.' : '뒤쪽 계단까지 길을 안내했다. 마지막 줄에서 흔드는 손이 돔 전체를 울릴 만큼 커 보였다.', '“앙코르 때는 제가 먼저 와서 옆자리를 맡아 둘게요.”');
  }
  if (state.chapter === 2 && q.reply != null) return journeyTalk('말풍선 벽화', '“' + journeyLetters[q.reply] + '” 잉크가 마른 뒤에도 내 글씨가 벽 위에 남았다.');
  return null;
}
