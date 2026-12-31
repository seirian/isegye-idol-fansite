/* Local collection and results. The original game record is never written here. */
(() => {
  'use strict';
  const E = globalThis.CourierEngine, W = globalThis.CourierWeapons;
  const weapons = [...Object.values(W.primaries), ...W.supports];
  const combos = E.EVOLUTIONS.filter(recipe => !weapons.some(w => w.id === recipe.id));
  const gear = new Map(E.UPGRADES.map(item => [item.id, item.name]));
  const difficulties = Object.keys(E.DIFFICULTIES);
  const cleared = s => !s.endless && s.mode === 'won';
  // A stamp is earned from one completed attempt, even if the run ended in defeat.
  const stamps = [
    ['first', '첫 소인', '첫 번째 우체통에 배송', s => s.deliveries >= 1,
      'M3 5h18v14H3z M3 6l9 7 9-7 M3 19l6-8 M21 19l-6-8'],
    ['rush', '번개 배달', '특급 배송 5회 발동', s => s.stats.surges >= 5,
      'M14 2L4 14h7l-1 8L20 10h-7z'],
    ['elite', '길을 여는 별', '정예 적 3마리 처치', s => s.stats.elites >= 3,
      'M12 2l3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z'],
    ['night', '새벽의 종착역', '야간 배송 완주', cleared,
      'M20 15A9 9 0 0 1 9 3a9 9 0 1 0 11 12 M17 3v6 M14 6h6'],
    ['perfect', '흠 없는 봉투', '피격 없이 야간 배송 완주', s => cleared(s) && s.stats.hits === 0,
      'M12 2l8 4v6q0 6-8 10-8-4-8-10V6z M8 12l3 3 5-6'],
    ['endless', '끝없는 여정', '무한 배송에서 10곳 배송', s => s.endless && s.deliveries >= 10,
      'M12 12C8 4 2 6 2 12s6 8 10 0 10-6 10 0-6 8-10 0'],
    ['ine', '수호의 별', '피격 2회 이하로 야간 배송 완주', s => cleared(s) && s.stats.hits <= 2],
    ['jing', '시간의 주인', '특기 6회 사용', s => s.stats.skills >= 6],
    ['lilpa', '밤하늘 곡예', '대시 20회 사용', s => s.stats.dashes >= 20],
    ['jururu', '마음 수집가', '편지 100통 수집', s => s.stats.letters >= 100],
    ['gosegu', '구름 돌파', '적 150마리 처치', s => s.stats.kills >= 150],
    ['viichan', '푸른 새벽', '체력을 가득 채워 야간 배송 완주', s => cleared(s) && s.hearts === s.maxHearts]
  ];
  const slot = (member, difficulty, endless) => [member, difficulty, endless ? 'endless' : 'night'].join('.');
  const number = n => Number.isSafeInteger(n) && n >= 0 ? n : 0;
  const format = n => n.toLocaleString('ko-KR');
  let key, localOnly = false, notices = [];
  let journal = validate(null);

  function validate(raw) {
    const data = raw?.version === 1 ? raw : {};
    const known = (list, ids) => Array.isArray(list) ? ids.filter(id => list.includes(id)) : [];
    const record = {};
    for (const member of E.MEMBER_LIST) {
      for (const difficulty of difficulties) {
        for (const endless of [false, true]) {
          const id = slot(member.id, difficulty, endless), entry = data.record?.[id];
          if (!entry) continue;
          record[id] = {best:number(entry.best), deliveries:number(entry.deliveries), won:entry.won === true};
        }
      }
    }
    const ids = weapons.map(w => w.id);
    return {version:1, record, stamps:known(data.stamps, stamps.map(s => s[0])),
      weapons:known(data.weapons, ids), evolved:known(data.evolved, E.EVOLUTIONS.map(e => e.id))};
  }

  function refresh() {
    if (localOnly) return;
    let raw;
    try { raw = localStorage.getItem(key); }
    catch { localOnly = true; return; }
    try { journal = validate(JSON.parse(raw)); }
    catch { journal = validate(null); }
  }

  function best(member, difficulty, endless) {
    return journal.record[slot(member, difficulty, endless)]?.best ?? 0;
  }

  function finish(s) {
    refresh();
    const id = slot(s.member, s.difficulty, s.endless);
    const prev = journal.record[id] ?? {best:0, deliveries:0, won:false};
    const score = number(s.score);
    journal.record[id] = {
      best:Math.max(prev.best, score), deliveries:Math.max(prev.deliveries, s.deliveries),
      won:prev.won || cleared(s)
    };
    notices = [];
    for (const [code, name, , meets] of stamps) {
      if (Object.hasOwn(E.MEMBERS, code) && code !== s.member) continue;
      if (!journal.stamps.includes(code) && meets(s)) {
        journal.stamps.push(code);
        notices.push(name);
      }
    }
    for (const weapon of weapons) {
      if (weapon.id !== s.member && weapon.id !== s.support) continue;
      if (!journal.weapons.includes(weapon.id)) journal.weapons.push(weapon.id);
    }
    for (const evo of s.evolutions) {
      if (!journal.evolved.includes(evo.id)) journal.evolved.push(evo.id);
    }
    if (!localOnly) {
      try { localStorage.setItem(key, JSON.stringify(journal)); }
      catch { localOnly = true; }
    }
    return {newBest:score > prev.best, best:journal.record[id].best};
  }

  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function stampIcon(code, path) {
    const frame = node('div', 'postmark');
    frame.setAttribute('aria-hidden', 'true');
    if (path) {
      const ns = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(ns, 'svg');
      const lines = document.createElementNS(ns, 'path');
      svg.setAttribute('viewBox', '0 0 24 24');
      lines.setAttribute('d', path);
      svg.append(lines); frame.append(svg);
    } else {
      const portrait = document.querySelector(`.member-card[data-member="${code}"] canvas`);
      if (portrait) {
        const icon = node('canvas');
        icon.width = icon.height = 120;
        icon.getContext('2d').drawImage(portrait, 0, 0, 120, 120);
        frame.append(icon);
      }
    }
    return frame;
  }

  function showStamps(page) {
    page.append(node('p', 'journal-note', '한 판에서 조건을 채우면 결과 화면에서 소인을 받아요.'));
    for (const isMember of [false, true]) {
      const group = stamps.filter(([code]) => Object.hasOwn(E.MEMBERS, code) === isMember);
      const count = group.filter(([code]) => journal.stamps.includes(code)).length;
      page.append(node('h3', '', `${isMember ? '멤버별 도전' : '배송 업적'} · ${count} / ${group.length}`));
      const list = node('ul', 'journal-grid');
      for (const [code, name, hint, , path] of group) {
        const earned = journal.stamps.includes(code);
        const item = node('li', earned ? 'journal-stamp collected' : 'journal-stamp');
        const copy = node('div');
        copy.append(node('b', '', name),
          node('small', '', `${isMember ? E.MEMBERS[code].name + ' · ' : ''}${earned ? '획득' : '도전 중'}`),
          node('p', '', hint));
        item.append(stampIcon(code, path), copy);
        list.append(item);
      }
      page.append(list);
    }
  }

  function showWeapons(page) {
    page.append(node('p', 'journal-note', `발견 ${journal.weapons.length} / ${weapons.length} · 진화 ${journal.evolved.length} / ${E.EVOLUTIONS.length}`));
    for (const [title, entries] of [['멤버 전용 무기', Object.values(W.primaries)], ['보조 무기', W.supports]]) {
      page.append(node('h3', '', title));
      const list = node('ul', 'journal-grid');
      for (const w of entries) {
        const owner = E.MEMBERS[w.id]?.name;
        const evolved = journal.evolved.includes(w.id);
        const unlocked = journal.weapons.includes(w.id);
        const status = evolved ? '진화 완료' : unlocked ? '발견' : '미발견';
        const item = node('li', evolved ? 'journal-weapon collected' : 'journal-weapon');
        item.append(node('b', '', w.name), node('small', '', owner ? `${owner} · ${status}` : status),
          node('p', '', w.description));
        const recipe = node('details');
        recipe.append(node('summary', '', `+ ${gear.get(w.requires)}`), node('strong', '', w.evolvedName),
          node('p', '', w.evolvedDescription));
        item.append(recipe); list.append(item);
      }
      page.append(list);
    }
    page.append(node('h3', '', '장비 두 개로 진화'));
    const list = node('ul', 'journal-grid');
    for (const combo of combos) {
      const evolved = journal.evolved.includes(combo.id);
      const item = node('li', evolved ? 'journal-weapon collected' : 'journal-weapon');
      item.append(node('b', '', combo.name), node('small', '', evolved ? '진화 완료' : '미발견'),
        node('p', '', combo.requires.map(id => gear.get(id)).join(' + ')), node('p', '', combo.description));
      list.append(item);
    }
    page.append(list);
  }

  function showRecords(page) {
    page.append(node('p', 'journal-note', '2.0 최고 점수와 가장 멀리 배송한 곳을 모드별로 기록해요.'));
    for (const endless of [false, true]) {
      const table = node('table', 'journal-records');
      table.append(node('caption', '', endless ? '무한 배송' : '야간 배송'));
      const top = table.createTHead().insertRow();
      for (const name of ['멤버', ...difficulties.map(d => E.DIFFICULTIES[d].name)]) {
        const label = node('th', '', name);
        label.scope = 'col'; top.append(label);
      }
      const body = table.createTBody();
      for (const member of E.MEMBER_LIST) {
        const row = body.insertRow();
        const name = node('th', '', member.name);
        name.scope = 'row'; row.append(name);
        for (const d of difficulties) {
          const info = journal.record[slot(member.id, d, endless)];
          const cell = row.insertCell();
          if (!info) { cell.textContent = '—'; continue; }
          cell.append(node('b', '', format(info.best)), node('small', '', info.won ? '완주' : `${info.deliveries}곳`));
        }
      }
      page.append(table);
    }
  }

  function init(baseKey) {
    key = baseKey + ':journal:v1';
    refresh();
    const open = document.getElementById('journal-button');
    const dialog = node('dialog', 'journal');
    dialog.id = 'journal-dialog';
    dialog.setAttribute('aria-labelledby', 'journal-title');
    open.setAttribute('aria-haspopup', 'dialog');
    const title = node('h2', '', '배송 도감');
    title.id = 'journal-title';
    const close = node('button', 'dialog-close', '×');
    close.setAttribute('aria-label', '배송 도감 닫기');
    close.addEventListener('click', () => dialog.close());
    const top = node('div', 'journal-top');
    const nav = node('div', 'journal-nav');
    const page = node('div', 'journal-page');
    page.tabIndex = 0;
    page.setAttribute('role', 'region');
    function select(button, render) {
      for (const tab of nav.children) tab.setAttribute('aria-pressed', String(tab === button));
      page.setAttribute('aria-label', button.textContent);
      page.replaceChildren();
      render(page);
      if (localOnly) page.prepend(node('p', 'journal-note', '이 탭을 닫으면 새 기록이 사라져요.'));
      page.scrollTop = 0;
    }
    for (const [label, render] of [['소인첩', showStamps], ['무기 도감', showWeapons], ['기록실', showRecords]]) {
      const button = node('button', '', label);
      button.addEventListener('click', () => select(button, render));
      nav.append(button);
    }
    top.append(close, title, nav); dialog.append(top, page);
    document.body.append(dialog);
    open.addEventListener('click', () => {
      refresh();
      select(nav.firstElementChild, showStamps);
      dialog.showModal();
    });
  }

  function result(s) {
    const box = node('section', 'journal-result');
    if (notices.length) box.append(node('p', 'journal-earned', `새 소인 · ${notices.join(' · ')}`));
    if (localOnly) box.append(node('p', '', '새 기록은 이 탭에서만 볼 수 있어요.'));
    const details = node('details');
    const rows = Object.entries(s.contributions).filter(([, v]) => v.damage > 0)
      .sort((a, b) => b[1].damage - a[1].damage);
    const total = rows.reduce((sum, [, v]) => sum + v.damage, 0);
    function name(id) {
      return s.evolutions.find(e => e.id === id)?.name ?? weapons.find(w => w.id === id)?.name
        ?? ({bolt:'자동 별탄', anchor:'봉인된 닻', surge:'특급 배송'})[id] ?? '추가 공격';
    }
    const bestHit = rows.length ? ` · 1위 ${name(rows[0][0])}` : '';
    details.append(node('summary', '', '무기별 피해량' + bestHit));
    if (!rows.length) details.append(node('p', '', '이번 배송에서는 적에게 피해를 주지 못했어요.'));
    for (const [id, stat] of rows) {
      const row = node('div', 'journal-damage');
      const bar = node('progress');
      bar.max = total; bar.value = stat.damage;
      bar.setAttribute('aria-label', `${name(id)} 피해 비중`);
      row.append(node('b', '', name(id)), node('span', '',
        `${format(Math.round(stat.damage))} 피해 · ${stat.kills} 처치 · ${Math.round(100 * stat.damage / total)}%`), bar);
      details.append(row);
    }
    const missing = E.EVOLUTIONS.filter(e => !journal.evolved.includes(e.id));
    const next = missing.find(e => e.id === s.member) ?? missing.find(e => e.id === s.support)
      ?? missing.find(e => !Object.hasOwn(E.MEMBERS, e.id)) ?? missing[0];
    if (next) {
      const owner = E.MEMBERS[next.id]?.name;
      const recipe = next.requires.map(id => gear.get(id)).join(' + ');
      details.append(node('p', '', `다음 진화에 도전해 보세요. ${owner ? owner + ' · ' : ''}${recipe} → ${next.name}`));
    }
    box.append(details);
    return box;
  }

  globalThis.CourierJournal = Object.freeze({init, finish, result, best});
})();
