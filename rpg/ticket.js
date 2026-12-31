import { CHAPTERS, MEMBERS } from './content.js';
import { journeyRoute, journeyQuest, journeyEnding } from './journey.js';

const ticketRoles = {
  jingburger: '조명 · 돌파', ine: '치유 · 빙결', jururu: '환영 · 약점',
  lilpa: '수호 · 반격', viichan: '응원 · 연쇄', gosegu: '반전 · 차단'
};
const ticketTalents = {
  guard: ['앞줄의 약속', '이파리가 조명이나 중계기 곁 한 칸 안에서 자동으로 보호하고 받는 피해를 35% 줄여요.', '보호에 성공하면 체력도 8 회복해요.'],
  relay: ['후렴의 신호', '이파리가 응원하거나 장치를 쓰면 다음 동료의 이동이 한 칸 늘고 위력이 35% 올라요.', '이동 보너스가 두 칸으로 늘어요.']
};
const ticketBadges = ['✧','❅','✎','✦','⚑','☾'];

// Each of the 64 possible paths has a seat. Imported tickets have no fabricated choices.
export function ticketSeat(state) {
  if (state.mode !== 'ending') return '미지정';
  if (state.routes.includes(null)) return '첫 공연 초대석';
  const number = state.routes.reduce((total, branch) => total * 2 + branch, 0);
  return `${String.fromCharCode(65 + Math.floor(number / 8))}열 ${String(number % 8 + 1).padStart(2,'0')}번`;
}

export function renderTicket(state, escape, full = true) {
  const end = state.mode === 'ending';
  const stamps = CHAPTERS.map((chapter,i) => {
    const chosen = state.routes[i], met = state.met.includes(chapter.member);
    const route = journeyRoute(i,chosen);
    const name = chosen !== null ? route.stamp : met ? '기록 없음' : '—';
    return `<li class="stamp ${chosen !== null ? 'inked' : ''}"><span aria-hidden="true">${ticketBadges[i]}</span><b>${chapter.year}</b><small>${escape(name)}</small></li>`;
  }).join('');
  const chapters = CHAPTERS.flatMap((chapter,i) => {
    if (state.routes[i] === null) return [];
    const route = journeyRoute(i,state.routes[i]);
    return [`<li><b>${chapter.year}　${escape(chapter.meeting.choices[state.routes[i]].label)}</b><p>${escape(end ? route.ending : route.effect)}</p></li>`];
  });
  return `<section class="pass" aria-label="이파리의 공연 티켓">
    <div class="pass-head"><div><small>2021 — 2026　·　ADMIT ONE</small><h2>마지막 앙코르</h2></div>
    <div class="seat"><small>나의 자리</small><b>${ticketSeat(state)}</b></div></div>
    <ol class="pass-stamps">${stamps}</ol>
    <div class="pass-bottom"><b>${end ? '마지막 객석' : '첫 관객의 쪽지'}</b><span>${escape(end ? journeyEnding(state) : journeyQuest(state))}</span></div>
  </section>${full && chapters.length ? `<ol class="ticket-choices">${chapters.join('')}</ol>` : ''}`;
}

export function renderTalentPicker(current, rank, inDialog = false) {
  return `<div class="talents" role="group" aria-label="이파리 특성">${Object.entries(ticketTalents).map(([key, [name,base,extra]]) =>
    `<button type="button" data-${inDialog ? 'modal-' : ''}action="talent" data-id="${key}" aria-pressed="${key === current}"><b>${name}</b>
      <span>${base}</span>${rank >= 2 ? `<strong>강화 · ${extra}</strong>` : ''}</button>`).join('')}</div>
      ${rank >= 3 ? '<p class="duet-unlocked">합동 마무리 개방 · 서로 다른 두 사람의 공격을 연달아 이으면 마지막 일격이 더 강해져요.</p>' : ''}`;
}

export function renderLineup(state, draft, {sprite,escape}) {
  const ready = draft.members.length === Math.min(2,state.met.length);
  const roster = state.met.map(id => {
    const pos = draft.members.indexOf(id), m = MEMBERS[id];
    return `<button class="roster-member" data-modal-action="roster" data-id="${id}" aria-pressed="${pos !== -1}">
      <span class="portrait-frame">${sprite('member',id)}</span>
      <span class="role"><b>${escape(m.name)}</b>　${ticketRoles[id]}<small>${escape(m.skill.name)} · ${escape(m.skill.description)}</small></span>
      <span class="slot-id">${pos < 0 ? '대기' : '출전 ' + (pos+1)}</span></button>`;
  }).join('');
  return `<div class="lineup-head"><b>이파리 + 동료 ${draft.members.length} / 2</b><span>${draft.members.map(id=>escape(MEMBERS[id].name)).join(' · ')}</span></div>
    <p class="dialog-copy">${state.met.length <= 2 ? '세 번째 동료부터 출전할 두 명을 고를 수 있어요.' : '출전 중인 동료를 누른 뒤 새 동료를 고르세요. 대기 중인 동료의 지원은 전투당 모두 합쳐 한 번입니다.'}</p>
    <div class="roster">${roster}</div>
    ${state.upgrades.length ? `<h3>이파리 특성</h3>${renderTalentPicker(draft.talent,state.upgrades.length,true)}` : '<p class="dialog-note">첫 무대를 마치면 이파리의 특성이 열립니다.</p>'}
    <div class="lineup-commit"><button class="secondary" data-modal-action="close">취소</button><button class="primary" data-modal-action="apply" ${ready ? '' : 'disabled'}>${ready ? '편성 완료' : '동료를 골라 주세요'}</button></div>`;
}

export function renderTicketEnding(state, {escape, sprite, order, world}) {
  const contributors = state.finalContributions.map(id=>MEMBERS[id].name);
  return `<section class="ending"><div class="final-stage">${world(4)}
    <div class="end-curtain"><p class="eyebrow">THE LAST ENCORE　/　${ticketSeat(state)}</p>
    <h1 class="display-title">당신의 자리에서, 앙코르.</h1>
    <div class="ending-cast">${order.slice(0,3).map(id => sprite('member',id)).join('')}${sprite('cast',0)}${order.slice(3).map(id => sprite('member',id)).join('')}</div>
    <p>${contributors.length ? escape(contributors.join(' · ')) + '　/　마지막 시험에서 함께 이어 낸 빛이 객석을 향합니다.' : '여섯 해의 불빛이 당신의 객석을 비춥니다.'}</p></div></div>
    ${renderTicket(state,escape,false)}
    <div class="button-row"><button class="primary" data-action="journal">우리의 기록첩 펼치기 ↗</button><button class="secondary" data-action="ending-story">엔딩 이야기 다시 읽기</button><button class="text-button" data-action="home">시작 화면으로</button></div>
    <div class="ending-stats"><div><b>6 / 6</b>함께한 동료</div><div><b>${state.records.length} / 12</b>발견한 기록</div><div><b>${state.stats.battles}전</b>친선 전투</div><div><b>${Math.floor(state.stats.seconds/60)}분</b>실제 플레이</div></div>
    <div class="ending-messages">${CHAPTERS.map((ch,i) => `<article><h2>${escape(MEMBERS[ch.member].name)}</h2><p>${escape(state.routes[i]===null ? MEMBERS[ch.member].ending : journeyRoute(i,state.routes[i]).ending)}</p></article>`).join('')}</div>
    <p class="ending-credits">여섯 멤버의 대사와 모험은 비공식 팬 창작입니다. 실제 활동 기록과 출처는 기록첩에 담았습니다.</p></section>`;
}
