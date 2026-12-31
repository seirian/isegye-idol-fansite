import { CONTENT, CHAPTERS, MEMBERS, UPGRADES, FINALE, ALL_FACTS } from './content.js';
import { createGame, dispatch, currentScene, describeObjective, enemyIntent, serialize, restore, SAVE_KEY, LEGACY_SAVE_KEY } from './engine.js';

import { combatDevices, combatObjective } from './combat.js';
import { journeyRoute, journeyQuest, journeyEnding } from './journey.js';
import { renderTicket, renderTicketEnding, renderTalentPicker, renderLineup } from './ticket.js';
import { renderField, paintField, loadFieldArt, fieldRoute } from './field.js';
import { renderTacticalBattle, mountTacticalBattle } from './tactics-view.js';
import { renderMeeting, meetingSpeaker, createMeetingReplay, relicActionLabel } from './story.js';

import { activateGameFonts, gameFontNotices } from './fonts.js';

activateGameFonts();

const uiMain = document.getElementById('game-main');
const uiDialog = document.getElementById('rpg-dialog');
const uiDialogContent = document.getElementById('dialog-content');
const uiAnnouncer = document.getElementById('announcer');
const uiSettingsKey = 'isegye:rpg:settings:v1';
const uiMemberOrder = ['ine', 'jingburger', 'lilpa', 'jururu', 'gosegu', 'viichan'];
const uiEscape = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
let uiSettings = { sound: false, dark: matchMedia('(prefers-color-scheme: dark)').matches, reduceMotion: matchMedia('(prefers-reduced-motion: reduce)').matches };
let uiState = createGame();
let uiHasSave = false;
let uiHasSession = false;
let uiStarted = false;
let uiSupportOpen = false;
let uiSavingAvailable = true;
let uiStorageWarned = false;
let uiNoticeTimer = null;
let uiFeedbackTimer = null;
let uiAudio = null;
let uiPathTimer = null;
let uiWalking = false;
let uiDestination = null;
let uiLastTime = performance.now();
let uiDialogKind = '';
let uiReplay = null;
let uiDraft = null;
let uiTalentChoice = null;
let uiReplayFromJournal = false;
let uiPreviousFocus = null;
let uiLastAnnouncement = '';

function uiNotice(message, persistent = false) {
  clearTimeout(uiNoticeTimer);
  const node = document.getElementById('save-notice');
  node.textContent = message;
  node.classList.add('visible');
  if (!persistent) uiNoticeTimer = setTimeout(() => node.classList.remove('visible'), 6500);
}
function uiStorageFailure() {
  uiSavingAvailable = false;
  if (!uiStorageWarned) { uiStorageWarned = true; uiNotice('브라우저에 저장할 수 없습니다. 현재 탭에서는 계속할 수 있지만, 탭을 닫으면 진행이 사라질 수 있어요.', true); }
}
try {
  const settings = JSON.parse(localStorage.getItem(uiSettingsKey) || 'null');
  if (settings && typeof settings === 'object') for (const key of ['sound', 'dark', 'reduceMotion']) if (typeof settings[key] === 'boolean') uiSettings[key] = settings[key];
} catch (error) {
  if (!(error instanceof SyntaxError)) uiStorageFailure();
}
try {
  const saved = localStorage.getItem(SAVE_KEY);
  const current = saved && restore(saved);
  const earlier = current ? null : localStorage.getItem(LEGACY_SAVE_KEY);
  if (saved || earlier) {
    const restored = current || restore(earlier);
    if (restored) {
      uiState = restored; uiHasSave = true; uiHasSession = true;
      if (!current) uiNotice('이전 모험을 찾았습니다. 이어서 시작하면 2.0에 따로 저장하며 이전 기록은 유지합니다.');
    }
    else uiNotice('이전 저장 기록을 읽을 수 없습니다. 새 모험을 시작하면 이 게임의 기록만 다시 저장합니다.');
  }
} catch { uiStorageFailure(); }

function uiApplySettings() {
  document.documentElement.dataset.theme = uiSettings.dark ? 'dark' : 'light';
  document.documentElement.dataset.reducedMotion = String(uiSettings.reduceMotion);
}
for (const key of ['worlds', 'members', 'cast', 'meetings']) {
  if (typeof RPG_ART !== 'undefined' && /^data:image\/webp;base64,/.test(RPG_ART[key] || '')) document.documentElement.style.setProperty('--art-' + key, 'url("' + RPG_ART[key] + '")');
}
uiApplySettings();

function uiSave() {
  if (!uiStarted) return;
  uiHasSession = true;
  try {
    const encoded = serialize(uiState);
    localStorage.setItem(SAVE_KEY, encoded);
    if (localStorage.getItem(SAVE_KEY) !== encoded) return uiStorageFailure();
    uiHasSave = true; uiSavingAvailable = true;
  }
  catch { uiStorageFailure(); }
}
function uiSaveSettings() {
  try { localStorage.setItem(uiSettingsKey, JSON.stringify(uiSettings)); }
  catch { uiStorageFailure(); }
}
// Short, user-enabled UI and environmental cues. No remote audio dependencies.
function uiSound(kind = 'talk') {
  if (!uiSettings.sound) return;
  try {
    uiAudio ||= new (window.AudioContext || window.webkitAudioContext)();
    if (uiAudio.state === 'suspended') uiAudio.resume().catch(() => {});
    const now = uiAudio.currentTime;
    const sweep = (from,to,time,level,type='sine',delay=0) => {
      const wave = uiAudio.createOscillator(), envelope = uiAudio.createGain();
      const start = now+delay;
      wave.type = type;
      wave.frequency.setValueAtTime(from,start);
      wave.frequency.exponentialRampToValueAtTime(to,start+time);
      envelope.gain.setValueAtTime(.0001,start);
      envelope.gain.exponentialRampToValueAtTime(level,start+.007);
      envelope.gain.exponentialRampToValueAtTime(.0001,start+time);
      wave.connect(envelope); envelope.connect(uiAudio.destination);
      wave.start(start); wave.stop(start+time+.01);
    };
    if (kind==='battle') {
      sweep(245,47,.21,.069,'triangle');
      sweep(1300,180,.08,.016,'sawtooth');
    } else if (kind==='defend') {
      sweep(690,190,.09,.041,'triangle'); sweep(155,88,.16,.038);
    } else if (kind==='bell' || kind==='win') {
      const freq = kind==='bell' ? 1090 : 790;
      sweep(freq,freq-6,.79,.046); sweep(freq*2.71,freq*2.69,.52,.012);
      if (kind==='win') sweep(380,1440,.42,.022,'triangle');
    } else if (kind==='support' || kind==='device') {
      const freq = kind==='device' ? [830,1410,620,330,960,570,1180][uiState.chapter] : 715;
      sweep(freq*.54,freq,.32,.042); sweep(freq*1.8,freq*2.1,.2,.018,'triangle');
    } else sweep(kind==='stamp'?240:480,kind==='stamp'?79:355,.105,.032,'triangle');
  } catch { /* Missing device or blocked AudioContext never interrupts the game. */ }
}

function uiActionSound(previous,action) {
  if (uiState.mode==='victory' || uiState.mode==='ending' || previous.defeated.length < uiState.defeated.length) return 'win';
  if (action.type==='support') return 'support';
  if (action.type==='tactic' && action.command==='use') return action.id==='bell' ? 'bell' : 'device';
  if (action.type==='battle') return action.move==='defend' ? 'defend' : action.move==='cheer' ? 'support' : 'battle';
  if (uiState.met.length > previous.met.length || action.type==='upgrade') return 'stamp';
  if (previous.solved.length < uiState.solved.length || action.type==='choose') return 'device';
  return 'talk';
}
// The field stays playable as soon as the encounter ends. Keep the outcome in
// the adventure log as well, so skipping the flourish loses no information.
function uiFieldFeedback(before) {
  if (uiState.mode !== 'explore') return;
  const joined = uiState.met.length > before.met.length;
  const solved = uiState.solved.length > before.solved.length;
  if (!joined && !solved && before.mode !== 'battle') return;
  const ch = uiChapter();
  const title = joined ? MEMBERS[ch.member].name + ' 합류' : solved ? ch.puzzle.title + ' 완성' : before.battle.name + ' · 무대 복원';
  const subtitle = joined ? journeyRoute(uiState.chapter,uiState.routes[uiState.chapter])?.effect || '동료 편성에서 기술을 확인하세요.'
    : solved ? ch.puzzleResult : '체력 +24　응원 +2　·　' + (before.battle.boss ? '다음 해로 가는 문이 열렸어요.' : '무대의 수문장이 길을 열었어요.');
  const notice = document.getElementById('field-feedback');
  notice.innerHTML = `${uiSprite('member',ch.member)}<span><b>${uiEscape(title)}</b><small>${uiEscape(subtitle)}</small></span>`;
  notice.hidden = false;
  clearTimeout(uiFeedbackTimer);
  uiFeedbackTimer = setTimeout(() => { notice.hidden=true; },3200);
}
function uiStopWalking() { clearTimeout(uiPathTimer); uiWalking = false; uiDestination = null; }
function uiAct(action, quiet = false) {
  if (!uiStarted || uiDialog.open) return;
  if (action.type !== 'move' && action.type !== 'tick') uiStopWalking();
  const previous = uiState;
  try { uiState = dispatch(uiState, action); }
  catch { uiNotice('이 행동을 진행하지 못했어요. 현재 장면은 유지됩니다.'); return; }
  if (action.type === 'tick') { uiSave(); return; }
  if (uiState === previous) return;
  if (!(action.type === 'tactic' && action.command === 'select')) uiSupportOpen = false;
  uiSave();
  if (!quiet && action.type !== 'move') uiSound(uiActionSound(previous,action));
  uiRender(action);
  uiFieldFeedback(previous);
  if (previous.mode !== uiState.mode && ['battle','upgrade','ending'].includes(uiState.mode)) window.scrollTo({top:0,behavior:'instant'});
  if (previous.mode !== uiState.mode && uiState.mode === 'defeat') uiMain.querySelector('[data-action="retry"]')?.scrollIntoView({block:'center'});
}
function uiSprite(kind, id, extra = '') { return `<span class="sprite ${kind}-sprite ${kind}-${uiEscape(id)} ${extra}" aria-hidden="true"></span>`; }
function uiWorld(index, extra = '') { return `<div class="world-art world-${index >= 6 ? 4 : Math.max(0, index)} ${extra}" aria-hidden="true"></div>`; }
function uiChapter() { return CHAPTERS[uiState.chapter] || FINALE; }
function uiTime(seconds) { const minutes = Math.floor((seconds || 0) / 60); return `${minutes}분`; }
function uiFocusMax() { return uiState.player.maxFocus || uiState.player.focusMax || 6 + uiState.upgrades.filter(x => x === 'bond').length; }
function uiMeter(current, maximum, kind = '') {
  return `<div class="meter ${kind}" role="meter" aria-label="${kind === 'focus' ? '응원' : '체력'}" aria-valuemin="0" aria-valuemax="${maximum}" aria-valuenow="${Math.max(0, current)}"><span data-fill="${Math.max(0, Math.min(100, current / maximum * 100))}"></span></div>`;
}
function uiPlayerStats() {
  const player = uiState.player;
  return `<div class="player-stats" aria-label="이파리 상태"><div class="player-badge">이파리 <b>Lv.${player.level}</b></div><div class="stat"><div class="stat-label"><span>체력</span><b>${player.hp} / ${player.maxHp}</b></div>${uiMeter(player.hp, player.maxHp)}</div><div class="stat"><div class="stat-label"><span>응원</span><b>${player.focus} / ${uiFocusMax()}</b></div>${uiMeter(player.focus, uiFocusMax(), 'focus')}</div></div>`;
}
function uiRenderCover() {
  const completed = uiState.mode === 'ending';
  const savedChapter = uiHasSession ? uiState.chapter : 0;
  const world = completed ? 4 : savedChapter;
  const action = uiHasSession
    ? `<button class="primary" data-action="continue">${completed ? '앙코르 다시 보기' : '이어서 모험하기'} <span aria-hidden="true">→</span></button>
       <button class="secondary" data-action="new-confirm">새 모험</button>`
    : '<button class="primary" data-action="start">모험 시작하기 <span aria-hidden="true">→</span></button><button class="secondary" data-action="how-to">플레이 안내</button>';
  const progress = uiHasSession ? `<p class="continue-note">${completed ? '마지막 객석에 도착했어요.' : uiEscape(uiChapter().title)} · ${uiTime(uiState.stats.seconds)} · ${uiSavingAvailable && uiHasSave ? '이 기기에 저장됨' : '현재 탭에만 남아 있어요.'}</p>` : '';
  return `<section class="cover cover-ticket" aria-labelledby="cover-title">
    <div class="cover-copy"><p class="eyebrow">✧　2021 — 2026　 /　 2.0</p>
      <h1 id="cover-title" class="display-title">이파리 연대기<span>마지막 앙코르</span></h1>
      <p class="cover-desc">좌석 번호가 지워진 공연 티켓 한 장.<br>여섯 동료와 무대를 되살리며<br>당신을 기다리는 자리를 찾으세요.</p>
      <div class="button-row">${action}</div>${progress}
    </div>
    <div class="cover-art">${uiWorld(world)}<div class="cover-hero">${uiSprite('cast',0)}</div></div>
    <div class="glimmers" aria-hidden="true"></div><div class="ticket-edge" aria-hidden="true">THE LAST ENCORE　 ·　 001</div>
  </section>
  <section class="route-map" aria-label="여섯 해의 여정">
    <div class="chapter-heading"><h2>여섯 해의 여정</h2><span>파티 전술 RPG　·　자동 저장</span></div>
    <div class="chapter-strip">${CHAPTERS.map((chapter,index)=>`<article class="chapter-card ${savedChapter > index ? 'is-complete' : ''}">
      <div class="chapter-art">${uiWorld(index)}${uiSprite('member',chapter.member)}</div>
      <span class="chapter-number">${chapter.year}　·　${uiEscape(MEMBERS[chapter.member].name)}</span>
      <strong>${uiEscape(chapter.title)}</strong></article>`).join('')}</div>
  </section>`;
}
function uiNearby(scene = currentScene(uiState)) {
  return (scene.objects || []).filter(obj => Math.abs(obj.x - uiState.position.x) + Math.abs(obj.y - uiState.position.y) <= 1);
}
function uiMap(scene) {
  const near = uiNearby(scene);
  return `<div class="stage-wrap"${uiState.mode === 'explore' ? '' : ' inert'}><div class="stage-topline"><span class="place-pill">${uiEscape(scene.title)}</span><span class="room-mark">${uiState.chapter < 6 ? `장소 ${uiState.room + 1} / 3` : 'THE LAST ENCORE'}</span></div>${renderField(scene, uiState, uiSprite)}<div class="stage-foot"><span class="keyboard-note"><kbd>W A S D</kbd> / <kbd>↑ ↓ ← →</kbd> 이동　<kbd>E</kbd> 대화·조사</span><span class="touch-note">장소를 누르면 이동 · 인물을 누르면 대화</span><span class="save-indicator">${uiSavingAvailable ? '◌ 자동 저장' : '저장 불가 · 탭 유지'}</span></div>${uiState.mode === 'explore' ? `<div class="mobile-controls"><div class="dpad" role="group" aria-label="이동 버튼"><button class="up" data-action="move" data-dx="0" data-dy="-1" aria-label="위로 이동">↑</button><button class="left" data-action="move" data-dx="-1" data-dy="0" aria-label="왼쪽으로 이동">←</button><button class="down" data-action="move" data-dx="0" data-dy="1" aria-label="아래로 이동">↓</button><button class="right" data-action="move" data-dx="1" data-dy="0" aria-label="오른쪽으로 이동">→</button></div><button class="primary interact-button" data-action="interact-near" ${near.length ? '' : 'disabled'}>${near.length ? uiEscape(near[0].name) + ' ↗' : '대상 옆으로 이동'}</button></div>` : ''}</div>`;
}
function uiCompanions() {
  const canEdit = uiState.mode === 'explore' && uiState.met.length;
  const companions = uiMemberOrder.map(id => uiState.met.includes(id)
    ? `<button class="companion-chip ${uiState.party.includes(id) ? 'picked' : ''}" data-action="replay" data-id="${id}" title="${MEMBERS[id].name} 첫 만남 다시 보기" aria-label="${MEMBERS[id].name} 첫 만남 다시 보기">${uiSprite('member', id)}</button>`
    : '<div class="companion-chip locked" aria-label="아직 만나지 않은 동료">?</div>').join('');
  return `<section class="companions-card" aria-label="함께하는 동료">
    <div class="party-heading"><h2>함께하는 여섯 빛 · ${uiState.met.length} / 6</h2></div>
    <div class="companion-row">${companions}</div>
    <div class="travel-actions"><button class="primary" data-action="lineup" ${canEdit ? '' : 'disabled'}>동료 편성</button>
    <button class="secondary" data-action="ticket">내 티켓 <span aria-hidden="true">↗</span></button></div>
    <div class="side-story"><b>첫 관객의 쪽지</b><span>${uiEscape(journeyQuest(uiState))}</span></div>
  </section>`;
}
function uiSidebar(scene) {
  return `<aside class="side-panel"><section class="quest-card"><h2>지금 할 일</h2><p class="objective">${uiEscape(describeObjective(uiState))}</p><p class="place-description">${uiEscape(scene.description || '')}</p><div class="chapter-progress" aria-label="${Math.min(uiState.chapter, 6)}개 장 완료">${CHAPTERS.map((_, i) => `<span class="${i < uiState.chapter ? 'done' : ''}"></span>`).join('')}</div>${uiState.help ? '<span class="help-tag">도움 모드 적용 중</span>' : ''}${uiState.mode === 'explore' ? `<div class="explore-actions">${uiNearby(scene).map(obj => `<button data-action="interact" data-id="${uiEscape(obj.id)}">${uiEscape(obj.name)} ↗</button>`).join('')}</div>` : ''}</section>${uiState.mode === 'explore' ? `<details class="points"><summary>이곳의 사람과 물건 · ${scene.objects.length}</summary>
    ${scene.objects.map(o=>`<button data-action="destination" data-id="${uiEscape(o.id)}">${uiEscape(o.name)} <span>${o.done ? '✓' : o.locked ? '잠김' : '이동 ↗'}</span></button>`).join('')}</details>` : ''}${uiCompanions()}<div class="journey-log" aria-label="최근 모험 기록">${(uiState.log || []).slice(0,2).reverse().map(line => `<p>${uiEscape(line)}</p>`).join('')}</div></aside>`;
}
function uiDialogue() {
  const d = uiState.dialogue;
  if (!d) return '';
  const member = d.member || (Object.values(MEMBERS).find(m => m.name === d.speaker) || {}).id;
  const portrait = member ? uiSprite('member', member) : uiSprite('cast', String(d.speaker || '').includes('우왁굳') ? 7 : 0);
  const line = d.lines[d.index] || '';
  return `<section class="story-panel" aria-label="대화"><div class="story-portrait">${portrait}</div><div><p class="speaker">${uiEscape(d.speaker || '이파리')}<span>STORY</span></p><p class="story-text">${uiEscape(typeof line === 'string' ? line : line.text)}</p><div class="story-footer"><small>${d.index + 1} / ${d.lines.length} · ${String(d.speaker).includes('실제 자료') ? '실제 활동 기록' : '창작 이야기'}</small><button class="primary" data-action="dialogue-next">${d.index + 1 === d.lines.length ? '계속하기' : uiEscape(relicActionLabel(uiState) || '다음')} <span aria-hidden="true">→</span></button></div></div></section>`;
}
function uiChoice() {
  const choice = uiState.choice;
  if (!choice) return '';
  return `<section class="choice-panel"><p class="eyebrow">A SMALL DECISION</p><h2>${uiEscape(choice.title)}</h2><p>${uiEscape(choice.text)}</p><div class="choices">${choice.options.map(option => `<button class="choice-button" data-action="choose" data-id="${uiEscape(option.id)}"><span>${uiEscape(option.label)}${option.description ? `<small>${uiEscape(option.description)}</small>` : ''}</span><span class="arrow" aria-hidden="true">→</span></button>`).join('')}</div></section>`;
}
function uiBattle() {
  return renderTacticalBattle(uiState, {
    sprite: uiSprite, world: uiWorld, escape: uiEscape,
    supportOpen: uiSupportOpen
  });
}
function uiResult() {
  if (uiState.mode === 'defeat') return `<section class="result-panel"><p class="eyebrow">TAKE A BREATH</p><h2>잠깐, 숨을 고르고</h2><p>걷던 길과 만난 동료들은 그대로 기다립니다.<br>이 전투의 시작부터 다시 도전할 수 있어요.</p><div class="button-row"><button class="primary" data-action="retry">다시 도전하기 ↗</button><button class="secondary" data-action="help-retry">도움받고 재도전</button></div><p class="map-help">도움 모드는 받는 피해를 줄여 줍니다. 설정에서 언제든 바꿀 수 있어요.</p></section>`;
  if (uiState.mode === 'victory') {
    const route = journeyRoute(uiState.chapter,uiState.routes[uiState.chapter]);
    return `<section class="result-panel chapter-clear"><p class="eyebrow">${uiChapter().year}　·　티켓에 남은 흔적</p>
      <h2>${uiEscape(route?.stamp || uiChapter().title)}</h2><p>${uiEscape(route?.ending || '함께한 동료와 다음 무대로 향합니다.')}</p>
      <button class="primary" data-action="next-chapter">${uiState.chapter >= 5 ? '마지막 무대로' : uiState.chapter % 2 === 0 ? '새로운 힘을 고르기' : '다음 해로 걸어가기'} →</button></section>`;
  }
  if (uiState.mode === 'upgrade') {
    const rank = uiState.upgrades.length + 1;
    return `<section class="result-panel growth"><p class="eyebrow">성장 ${rank} / 3　·　특성은 나중에 편성에서 바꿀 수 있어요.</p>
      <h2>어떤 이파리로 자랄까요?</h2>
      ${renderTalentPicker(uiTalentChoice || uiState.talent || 'guard',rank)}
      <h3>능력 하나를 키우고 출발하세요</h3>
      <div class="upgrade-grid">${UPGRADES.map(u => `<button data-action="upgrade" data-id="${u.id}"><strong>${uiEscape(u.name)}</strong><small>${uiEscape(u.description)}</small></button>`).join('')}</div></section>`;
  }
  return '';
}
function uiEnding() {
  return renderTicketEnding(uiState,{escape:uiEscape,sprite:uiSprite,order:uiMemberOrder,world:uiWorld});
}
function uiRender(lastAction = null) {
  document.getElementById('field-feedback').hidden = true;
  const active = document.activeElement;
  const focusAction = active?.dataset?.action;
  uiMain.dataset.mode = uiStarted ? uiState.mode : 'cover';
  const meeting = uiStarted && uiState.mode === 'dialogue' && uiState.pending?.kind === 'meet';
  uiMain.classList.toggle('in-meeting', meeting);
  document.body.classList.toggle('in-adventure', uiStarted);
  uiMain.dataset.chapter = String(uiState.chapter);
  uiMain.dataset.room = String(uiState.room);
  document.getElementById('pause-button').disabled = !uiStarted;
  if (!uiStarted) uiMain.innerHTML = uiRenderCover();
  else if (uiState.mode === 'ending') uiMain.innerHTML = uiEnding();
  else if (uiState.mode === 'upgrade') uiMain.innerHTML = uiResult();
  else if (meeting) uiMain.innerHTML = renderMeeting(uiState, {escape:uiEscape});
  else {
    const chapter = uiChapter(), scene = currentScene(uiState);
    const battleVisible = (uiState.mode === 'battle' || uiState.mode === 'defeat') && uiState.battle;
    const hud = `<div class="journey-bar"><div class="journey-title"><p class="eyebrow">${uiState.chapter < 6 ? `${uiEscape(chapter.year)} · 제${uiState.chapter + 1}장` : '종장'}</p><h1>${uiEscape(chapter.title)}</h1>${uiState.mode === 'battle' ? '<button data-action="guide" class="guide-link">전술 수첩</button>' : ''}</div>${uiPlayerStats()}</div>`;
    const panel = uiState.mode === 'dialogue' ? uiDialogue() : uiState.mode === 'choice' ? uiChoice() : uiResult();
    if (battleVisible) {
      uiMain.innerHTML = hud + uiBattle() + panel;
      mountTacticalBattle(uiMain, uiState, lastAction);
    } else {
      uiMain.innerHTML = hud + `<div class="game-layout"><div class="game-column"><div class="field-scene">${uiMap(scene)}${panel ? `<div class="scene-dialog">${panel}</div>` : ''}</div></div>${uiSidebar(scene)}</div>`;
      paintField(uiMain, scene, uiState, uiDestination);
    }
  }
  for (const node of uiMain.querySelectorAll('[data-fill]')) node.style.width = node.dataset.fill + '%';
  if (active?.classList.contains('field-board') && uiState.mode === 'explore') {
    uiMain.querySelector('.field-board')?.focus({preventScroll:true});
  }
  if (focusAction && !uiWalking && focusAction !== 'walk') {
    const keys = ['action','id','move','command','x','y','dx','dy','reply'];
    const candidate = [...uiMain.querySelectorAll('button[data-action]')].find(node =>
      keys.every(key => node.dataset[key] === active.dataset[key]));
    if (candidate && !candidate.disabled) candidate.focus({preventScroll:true});
  }
  if (!uiDialog.open && !uiMain.contains(document.activeElement) && (meeting || uiMain.querySelector('.scene-dialog'))) {
    uiMain.querySelector('.scene-dialog button:not(:disabled), [data-action="dialogue-next"]')?.focus({preventScroll:true});
  }
  const announcement = uiStarted ? uiState.mode === 'dialogue' ? `${(meeting ? meetingSpeaker(uiState) : uiState.dialogue?.speaker) || '이야기'}. ${uiState.dialogue?.lines[uiState.dialogue.index] || ''}` : uiState.mode === 'battle' ? `${(uiState.log || []).slice(0,2).reverse().join(' ')} 다음 행동: ${enemyIntent(uiState)?.text || ''}` : describeObjective(uiState) : '이파리 연대기. 마지막 앙코르.';
  if (announcement !== uiLastAnnouncement) { uiAnnouncer.textContent = announcement; uiLastAnnouncement = announcement; }
}
function uiWalk(x, y, objectId = null) {
  if (uiState.mode !== 'explore' || uiDialog.open || !uiStarted) return;
  uiStopWalking();
  const destination = {x, y, adjacent: !!objectId};
  const path = fieldRoute(currentScene(uiState), uiState.position, destination);
  if (!path) { uiNotice('이쪽에서는 닿을 수 없어요. 다른 길을 찾아보세요.'); return; }
  uiWalking = true;
  uiDestination = destination;
  const chapter = uiState.chapter, room = uiState.room;
  const next = () => {
    if (!uiWalking || uiState.mode !== 'explore' || uiDialog.open || uiState.chapter !== chapter || uiState.room !== room) { uiStopWalking(); return; }
    const step = path.shift();
    if (step) { uiAct({type:'move',dx:step.x - uiState.position.x,dy:step.y - uiState.position.y},true); uiPathTimer = setTimeout(next, uiSettings.reduceMotion ? 45 : 95); }
    else { uiStopWalking(); if (objectId) uiAct({type:'interact',id:objectId}); }
  };
  next();
}
function uiDialogFrame(title, body) { return `<div class="dialog-inner"><div class="dialog-heading"><h2 id="dialog-title">${uiEscape(title)}</h2><button class="close-dialog" data-modal-action="close" aria-label="닫기">×</button></div>${body}</div>`; }
function uiShowReplay(member) {
  if (!uiState.met.includes(member)) return;
  const chapterIndex = CHAPTERS.findIndex(chapter => chapter.member === member);
  uiReplay = createMeetingReplay(uiState, chapterIndex);
  uiReplayFromJournal = uiDialog.open && uiDialogKind === 'journal';
  uiOpenDialog('replay');
}
function uiAdvanceReplay(reply) {
  uiReplay = dispatch(uiReplay, {type:'dialogueNext', reply});
  if (uiReplay.mode === 'dialogue' && uiReplay.pending?.kind === 'meet') {
    uiOpenDialog('replay');
  } else if (uiReplayFromJournal) {
    uiOpenDialog('journal');
  } else {
    uiCloseDialog();
  }
}
function uiOpenDialog(kind) {
  document.getElementById('field-feedback').hidden = true;
  uiStopWalking(); uiSave(); uiDialogKind = kind;
  if (!uiDialog.open) uiPreviousFocus = document.activeElement;
  let title, body;
  if (kind === 'guide' && uiState.mode === 'battle') {
    title = '전술 수첩';
    const devices = combatDevices(uiState);
    const plan = uiState.chapter === 6 ? [
      '조명 두 개를 켠 뒤 소등될 칸에 서거나 가까이서 방어하세요. 막이 걷히면 응원 2를 모아 본체를 공격하세요.',
      '세 중계기를 동시에 켜고 지키세요. 멀리 있는 중계기도 방어할 때 응원 2로 복구할 수 있어요.',
      '이파리가 신호를 보내고 동료가 화답하세요. 기세를 절반까지 낮춘 뒤 한 턴에 두 사람이 연달아 본체를 공격하세요.'
    ][uiState.battle.phase] : uiState.battle.description;
    body = `<section class="briefing"><small>${uiEscape(uiState.battle.name)}</small>
      <h3>${uiEscape(combatObjective(uiState))}</h3><p>${uiEscape(plan)}</p>
      <ul>${devices.map(d=>`<li><b>${uiEscape(d.name)}</b>　${uiEscape(d.hint)}</li>`).join('')}</ul>
      <h3>장치에 다가가서 한 번 더 누르세요</h3>
      <p>각자 한 번 이동하고 한 번 행동해요. 먼저 움직일 아군을 골라 장치 버튼으로 다가가세요. 점등이나 조작은 그 아군의 행동을 씁니다. 행동을 다 쓰거나 턴 종료를 누르면 적의 차례예요.</p>
      <h3>빗금 칸과 남은 행동을 살피세요</h3>
      <p>위험한 줄에서 벗어나거나 방어하면 피해가 줄어요. 적을 사이에 두고 마주 서면 협공이 돼요. 잔향을 먼저 없애면 적의 행동을 한 번 끊을 수 있어요.</p>
      <h3>함께 모으는 응원</h3>
      <p>아군은 체력과 응원을 공유해요. 동료를 고르면 고유 기술을 쓸 수 있어요. 대기 동료는 전투당 한 번만 부를 수 있어요. 어려우면 설정에서 도움 모드를 켜 보세요.</p></section>
      <button class="primary" data-modal-action="close">전장으로 돌아가기 →</button>`;
  } else if (kind === 'lineup') {
    title = '동료 편성';
    uiDraft = { members:[...uiState.party], talent:uiState.talent || 'guard' };
    body = renderLineup(uiState,uiDraft,{sprite:uiSprite,escape:uiEscape});
  } else if (kind === 'ticket') {
    title = '나의 공연 티켓';
    body = renderTicket(uiState,uiEscape);
  } else if (kind === 'replay') {
    title = '첫 만남 다시 보기';
    body = renderMeeting(uiReplay, {escape:uiEscape, replay:true});
  } else if (kind === 'journal') {
    title = '우리의 기록첩';
    const memories = CHAPTERS.filter(chapter => uiState.met.includes(chapter.member));
    const replays = memories.length ? `<section class="journal-replays"><h3>첫 만남 다시 보기</h3><div class="button-row">${memories.map(chapter => `<button class="secondary" data-modal-action="replay" data-id="${chapter.member}">${uiEscape(MEMBERS[chapter.member].name)}</button>`).join('')}</div></section>` : '';
    body = `${uiHasSession ? renderTicket(uiState,uiEscape,false) : ''}${replays}<p class="journal-intro">모험 속에서 발견한 실제 활동 기록입니다. 엔딩 이후에는 놓친 기록도 모두 열립니다. 멤버 대사와 퍼즐은 창작이며, 아래 날짜·활동과 구분됩니다. 기존 아카이브의 확인 자료를 사용했습니다.</p><div class="journal-list">${ALL_FACTS.map(fact => (uiState.records.includes(fact.id) || uiState.mode === 'ending') ? `<article class="journal-entry"><span class="record-date">${uiEscape(fact.date)}${!uiState.records.includes(fact.id) ? ' · 엔딩 후 열린 기록' : ''}</span><h3>${uiEscape(fact.title)}</h3><p>${uiEscape(fact.text)}</p><a href="${uiEscape(fact.url)}" target="_blank" rel="noopener noreferrer">${uiEscape(fact.sourceTitle)} ↗</a></article>` : `<article class="journal-entry locked"><span class="record-date">아직 펼치지 않은 페이지</span><h3>${uiEscape(fact.date.slice(0,4))}년의 기록</h3><p>장소마다 남겨진 물건을 조사하면 그 안의 기억이 펼쳐집니다.</p></article>`).join('')}</div><p class="dialog-note">주요 연혁 확인 기준: 2026-10-23. Across Dimensions는 별도 앨범 카탈로그의 2026-11-09 확인 기록입니다. 공지일·발매일·공연일은 구분하며 이 목록은 전체 활동의 완전한 연표가 아닙니다.</p>`;
  } else if (kind === 'settings') {
    title = '모험 설정';
    body = `<label class="settings-row"><span><strong>작은 효과음</strong><small>행동과 전투에 짧은 소리를 더합니다.</small></span><input type="checkbox" data-setting="sound" ${uiSettings.sound ? 'checked' : ''}></label><label class="settings-row"><span><strong>어두운 화면</strong><small>종이와 메뉴의 밝기를 낮춥니다.</small></span><input type="checkbox" data-setting="dark" ${uiSettings.dark ? 'checked' : ''}></label><label class="settings-row"><span><strong>움직임 줄이기</strong><small>반짝임과 화면 효과를 줄입니다.</small></span><input type="checkbox" data-setting="reduceMotion" ${uiSettings.reduceMotion ? 'checked' : ''}></label><label class="settings-row"><span><strong>도움 모드</strong><small>받는 피해 40% 감소 · 주는 피해 20% 증가 · 적 차례 뒤 체력 5 회복</small></span><input type="checkbox" data-setting="help" ${uiState.help ? 'checked' : ''}></label><p class="dialog-note">저장은 이 브라우저에서만 유지됩니다. 기기를 바꾸거나 사이트 데이터를 지우면 이어할 수 없습니다. 다른 놀이터 게임의 기록에는 영향을 주지 않습니다.</p><div class="button-row"><button class="text-button" data-modal-action="new-confirm">이 게임의 모험을 처음부터 시작</button></div>`;
    const labels = {'Gowun Dodum':'고운돋움 (Gowun Dodum)', Jua:'주아체 (Jua)'};
    const notices = Object.entries(gameFontNotices()).map(([family, notice]) =>
      `<h3>${uiEscape(labels[family])}</h3><pre lang="en">${uiEscape(notice)}</pre>`).join('');
    body += `<details class="font-licenses"><summary>게임 글꼴과 라이선스</summary>${notices}</details>`;
  } else if (kind === 'new-confirm') {
    title = '새 티켓을 펼칠까요?';
    body = '<p class="dialog-copy">새 모험을 시작하면 이 게임에 저장된 현재 여정이 새 기록으로 바뀝니다.</p><div class="button-row"><button class="primary" data-modal-action="new-game">새 모험 시작</button><button class="secondary" data-modal-action="close">지금 여정 유지</button></div>';
  } else if (kind === 'pause') {
    title = '잠깐 쉬어 가요';
    body = `<p class="dialog-copy">${uiEscape(uiChapter().title)}에서 기다리고 있어요.<br>메뉴를 닫으면 지금 장면부터 계속됩니다.</p><div class="button-row"><button class="primary" data-modal-action="close">모험 계속하기 →</button><button class="secondary" data-modal-action="home">${uiSavingAvailable ? '저장하고 시작 화면으로' : '현재 탭에 유지하고 시작 화면으로'}</button></div><p class="dialog-note">현재 플레이 ${uiTime(uiState.stats.seconds)} · ${uiSavingAvailable ? '이 브라우저에 저장했습니다.' : '저장을 사용할 수 없습니다. 탭을 유지해 주세요.'}</p>`;
  } else if (kind === 'ending-story') {
    title = '마지막 앙코르';
    body = [...CONTENT.ending, journeyEnding(uiState)].map(line => `<p class="dialog-copy">${uiEscape(line)}</p>`).join('');
  } else {
    title = '모험을 시작하기 전에';
    body = '<p class="dialog-copy">이파리가 되어 여섯 시대의 작은 장소를 탐험합니다. 길 위의 물건을 조사하고, 동료와 힘을 모아 다음 장소로 가는 문을 여세요.</p><p class="dialog-copy">PC: 방향키 또는 WASD로 이동, E로 조사합니다. 화면의 장소와 인물을 눌러 이동할 수도 있어요.<br>모바일: 지도를 누르거나 방향 버튼을 사용하세요.</p><p class="dialog-copy">전투에서는 먼저 전장의 목표와 다음 위험을 확인하세요. 각자 이동하고 한 번씩 행동할 수 있어요. 누구부터 움직여도 됩니다. 모든 아군이 행동하면 적이 움직여요.</p><p class="dialog-copy">첫 만남의 선택은 길과 전투를 바꿔요. 내 티켓에서 남긴 흔적을 확인하고 동료 편성에서 데려갈 두 사람과 특성을 고르세요. 대기 동료는 한 전투에 한 번 지원할 수 있어요.</p><p class="dialog-copy">여섯 장과 마지막 시험을 지나면 엔딩에 도착합니다. 장면마다 자동 저장하며, 전투에 실패해도 그 전투부터 재도전할 수 있습니다.</p><p class="dialog-note">실제 소요 시간은 탐색과 선택 속도에 따라 달라집니다. 대사·모험은 팬 창작이며, 실제 활동 기록은 기록첩에서 볼 수 있습니다.</p><button class="primary" data-modal-action="close">알겠어요 →</button>';
  }
  uiDialog.classList.toggle('lineup-dialog', kind === 'lineup');
  uiDialog.classList.toggle('replay-dialog', kind === 'replay');
  uiDialogContent.innerHTML = uiDialogFrame(title, body);
  if (!uiDialog.open) uiDialog.showModal();
  if (kind === 'replay') uiDialogContent.querySelector('[data-action="dialogue-next"]')?.focus({preventScroll:true});
}
function uiCloseDialog() { uiDialog.close(); uiDialogContent.replaceChildren(); uiDialogKind = ''; uiLastTime = performance.now(); if (uiPreviousFocus?.isConnected) uiPreviousFocus.focus({preventScroll:true}); }
function uiStart(newGame) {
  if (newGame) uiTalentChoice = null;
  if (newGame) { const help = uiState.help; uiState = createGame(); uiState.help = help; }
  uiStarted = true; uiSupportOpen = false; uiLastTime = performance.now(); uiSave(); uiSound('talk'); uiRender(); uiMain.focus({preventScroll:true}); window.scrollTo({top:0,behavior:'instant'});
}
function uiHome() { uiStopWalking(); uiSave(); uiStarted = false; uiSupportOpen = false; uiRender(); uiMain.focus({preventScroll:true}); window.scrollTo({top:0,behavior:'instant'}); }
uiMain.addEventListener('click', event => {
  const button = event.target.closest('[data-action]');
  if (!button || button.disabled) return;
  const action = button.dataset.action;
  if (action === 'destination' && uiState.mode === 'explore') {
    const destination = currentScene(uiState).objects.find(obj=>obj.id === button.dataset.id);
    if (destination) uiWalk(destination.x,destination.y,destination.id);
    return;
  }
  if (action === 'guide') return uiOpenDialog('guide');
  if (action === 'lineup' && uiState.mode === 'explore' && uiState.met.length) return uiOpenDialog('lineup');
  if (action === 'ticket') return uiOpenDialog('ticket');
  if (action === 'replay') return uiShowReplay(button.dataset.id);
  if (action === 'start') return uiStart(true);
  if (action === 'continue') return uiStart(false);
  if (action === 'home') return uiHome();
  if (['journal','settings','how-to','new-confirm','ending-story'].includes(action)) return uiOpenDialog(action);
  if (action === 'support-toggle') { uiSupportOpen = !uiSupportOpen; uiRender(); return; }
  if (action === 'walk') return uiWalk(Number(button.dataset.x), Number(button.dataset.y));
  if (action === 'object') return uiWalk(Number(button.dataset.x), Number(button.dataset.y), button.dataset.id);
  if (action === 'interact-near') { const object = uiNearby()[0]; if (object) uiAct({type:'interact',id:object.id}); return; }
  if (action === 'move') { uiStopWalking(); return uiAct({type:'move',dx:Number(button.dataset.dx),dy:Number(button.dataset.dy)},true); }
  if (action === 'interact') return uiAct({type:'interact',id:button.dataset.id});
  if (action === 'dialogue-next' || action === 'dialogue-reply') return uiAct({type:'dialogueNext', reply:Number(button.dataset.reply)});
  if (action === 'tactic') return uiAct({type:'tactic', command:button.dataset.command, id:button.dataset.id, x:Number(button.dataset.x), y:Number(button.dataset.y)});
  if (action === 'choose') return uiAct({type:'choose',id:button.dataset.id});
  if (action === 'battle') return uiAct({type:'battle',move:button.dataset.move});
  if (action === 'support') { uiSupportOpen = false; return uiAct({type:'support',id:button.dataset.id}); }
  if (action === 'talent') {
    uiTalentChoice = button.dataset.id;
    for (const node of uiMain.querySelectorAll('[data-action="talent"]')) node.setAttribute('aria-pressed', String(node === button));
    return;
  }
  if (action === 'upgrade') {
    uiAct({type:'upgrade',id:button.dataset.id,talent:uiTalentChoice || uiState.talent || 'guard'});
    uiTalentChoice = null;
    return;
  }
  if (action === 'next-chapter') return uiAct({type:'nextChapter'});
  if (action === 'retry') return uiAct({type:'retry'});
  if (action === 'help-retry') { uiAct({type:'help',enabled:true},true); return uiAct({type:'retry'}); }
});
uiDialogContent.addEventListener('click', event => {
  const next = event.target.closest('[data-action="dialogue-next"],[data-action="dialogue-reply"]');
  if (next && uiDialogKind === 'replay') return uiAdvanceReplay(Number(next.dataset.reply));
  const button = event.target.closest('[data-modal-action]');
  if (!button) return;
  const action = button.dataset.modalAction;
  if (uiDialogKind === 'lineup' && (action === 'roster' || action === 'talent')) {
    const id = button.dataset.id;
    if (action === 'talent') uiDraft.talent = id;
    else if (uiDraft.members.includes(id)) uiDraft.members = uiDraft.members.filter(mid => mid !== id);
    else if (uiDraft.members.length < 2) uiDraft.members.push(id);
    else {
      uiDialogContent.querySelector('.lineup-head span').textContent = '먼저 출전 중인 동료를 한 명 빼 주세요.';
      return;
    }
    uiDialogContent.innerHTML = uiDialogFrame('동료 편성', renderLineup(uiState,uiDraft,{sprite:uiSprite,escape:uiEscape}));
    uiDialogContent.querySelector(`[data-modal-action="${action}"][data-id="${id}"]`)?.focus({preventScroll:true});
  } else if (uiDialogKind === 'lineup' && action === 'apply') {
    uiCloseDialog();
    uiAct({type:'party',members:uiDraft.members,talent:uiDraft.talent});
  } else if (action === 'replay') uiShowReplay(button.dataset.id);
  else if (action === 'close') uiCloseDialog();
  else if (action === 'home') { uiCloseDialog(); uiHome(); }
  else if (action === 'new-confirm') uiOpenDialog('new-confirm');
  else if (action === 'new-game') { uiCloseDialog(); uiStart(true); }
});
uiDialogContent.addEventListener('change', event => {
  const key = event.target.dataset.setting;
  if (key === 'help') { uiState = dispatch(uiState,{type:'help',enabled:event.target.checked}); if (uiStarted) uiSave(); uiRender(); }
  else if (['sound','dark','reduceMotion'].includes(key)) { uiSettings[key] = event.target.checked; uiApplySettings(); uiSaveSettings(); if (key === 'sound' && uiSettings.sound) uiSound('support'); }
});
uiDialog.addEventListener('cancel', event => { event.preventDefault(); uiCloseDialog(); });
document.getElementById('home-button').addEventListener('click', () => uiStarted ? uiOpenDialog('pause') : uiHome());
document.getElementById('journal-button').addEventListener('click', () => uiOpenDialog('journal'));
document.getElementById('settings-button').addEventListener('click', () => uiOpenDialog('settings'));
document.getElementById('pause-button').addEventListener('click', () => uiOpenDialog('pause'));
window.addEventListener('keydown', event => {
  if (uiDialog.open || !uiStarted || event.ctrlKey || event.metaKey || event.altKey || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return;
  const key = event.key.toLowerCase();
  if (key === 'escape') {
    event.preventDefault();
    if (uiSupportOpen) { uiSupportOpen=false; uiRender(); }
    else uiOpenDialog('pause');
    return;
  }
  if (uiState.mode === 'explore') {
    const directions = {arrowup:[0,-1],w:[0,-1],arrowdown:[0,1],s:[0,1],arrowleft:[-1,0],a:[-1,0],arrowright:[1,0],d:[1,0]};
    if (directions[key]) { event.preventDefault(); uiStopWalking(); const [dx,dy] = directions[key]; uiAct({type:'move',dx,dy},true); }
    else if (key === 'e') { event.preventDefault(); const obj = uiNearby()[0]; if (obj) uiAct({type:'interact',id:obj.id}); }
  } else if (uiState.mode === 'dialogue' && (key === 'e' || key === ' ')) { event.preventDefault(); if (!event.repeat) {
      if (uiMain.querySelector('.meeting-reply') && !event.target.matches('.meeting-reply')) {
        uiMain.querySelector('.meeting-reply').focus();
        return;
      }
      uiAct({type:'dialogueNext', reply:Number(event.target.dataset.reply)});
    } }
  else if (uiState.mode === 'battle' && !event.repeat && ['1','2','3','4'].includes(key)) { event.preventDefault(); if (key === '4') { uiSupportOpen = !uiSupportOpen; uiRender(); } else uiAct({type:'battle',move:({1:'attack',2:'defend',3:'cheer'})[key]}); }
});
document.addEventListener('visibilitychange', () => { uiStopWalking(); uiSave(); uiLastTime = performance.now(); if (document.hidden && uiStarted && !uiDialog.open) uiOpenDialog('pause'); });
window.addEventListener('pagehide', uiSave);
setInterval(() => {
  const now = performance.now(), seconds = Math.min(10,Math.floor((now - uiLastTime) / 1000));
  uiLastTime = now;
  if (seconds > 0 && uiStarted && !uiDialog.open && !document.hidden && uiState.mode !== 'ending') uiAct({type:'tick',seconds},true);
},5000);
Object.defineProperty(window, '__IPARI_RPG__', {value:Object.freeze({snapshot:() => JSON.parse(JSON.stringify(uiState)),scene:() => JSON.parse(JSON.stringify(currentScene(uiState))),intent:() => JSON.parse(JSON.stringify(enemyIntent(uiState) || {}))}),writable:false,configurable:false});
uiRender();
loadFieldArt(RPG_ART.scenery).then(() => {
  if (uiStarted && (uiMain.querySelector('.field-board') || uiMain.querySelector('.tac-art'))) uiRender();
}).catch(() => uiNotice('지형 그림을 읽지 못해 기본 지형으로 표시합니다.'));
