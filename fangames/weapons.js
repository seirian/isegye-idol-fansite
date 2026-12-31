/* Signature and companion weapons. All timers and collisions use simulation
 * time. The renderer only reads weaponFX, never deciding when a hit lands. */
(function (global) {
  'use strict';

  function weapon(id, name, description, requires, evolvedName, evolvedDescription, color) {
    return Object.freeze({id, name, description, requires, evolvedName, evolvedDescription, color});
  }

  const primaries = Object.freeze({
    ine: weapon('ine', '별빛 공전 우표', '주위를 도는 우표 두 장으로 적을 스쳐요.', 'magnet',
      '은하수 우표환', '편지를 주우면 앞쪽으로 궤도가 늘어나고 특급 배송 중엔 두 겹으로 돌아요.', '#ceacff'),
    jing: weapon('jing', '황금 시계태엽', '시곗바늘이 세 번 돌면 소인이 터져요. 감속 중엔 힘을 더 모아요.', 'spool',
      '자정의 종소리', '시계가 터지면 주변 적에게도 폭발이 번져요.', '#ffcd62'),
    lilpa: weapon('lilpa', '밤하늘 비행운', '달릴수록 잉크가 쌓여요. 지나온 길에서 별똥별이 튀어나와요.', 'speed',
      '유성 폭격 비행', '자신의 궤적을 가로지르면 교차점에 유성이 떨어져요.', '#8dcaff'),
    jururu: weapon('jururu', '하트 반송 편지', '적 사이를 튕긴 뒤 다시 돌아와요. 적이 하나면 두 번 맞혀요.', 'fan',
      '무한 반송 우편망', '돌아오는 편지가 적을 관통해요. 자석을 켜면 두 갈래로 날아가요.', '#ff9bc6'),
    gosegu: weapon('gosegu', '구름 대포', '적을 날려 보내요. 다른 적과 부딪치면 둘 다 피해를 받아요.', 'quill',
      '초대형 뭉게포', '부딪친 적까지 날아가며 연쇄 폭발을 일으켜요.', '#79edff'),
    viichan: weapon('viichan', '새싹 우편정원', '적의 발밑에 꽃을 피워요. 특기를 쓰면 정원이 자라요.', 'shield',
      '세계수 우체국', '정원 사이를 잇는 덩굴에 닿은 적도 피해를 받아요.', '#abea81')
  });
  const supports = Object.freeze([
    weapon('meteor', '별똥별 우편', '잠시 뒤 적의 머리 위로 별이 떨어져요.', 'ink',
      '유성 소나기', '첫 충돌 지점 양쪽에도 별이 떨어져요.', '#ffae75'),
    weapon('bell', '은방울', '퍼져 나가는 소리의 가장자리로 적을 맞혀요.', 'reach',
      '왕복 종소리', '퍼진 소리가 중심으로 돌아오며 다시 울려요.', '#ffe284'),
    weapon('rail', '급행 열차', '가까운 적을 향해 일직선으로 적을 관통해요.', 'quill',
      '교차 급행', '목표 지점에서 수직으로 갈라져 십자선을 그려요.', '#8ddfff'),
    weapon('snow', '서리 결정', '적 두 명에게 서리를 붙여 잠시 멈춰요.', 'ribbon',
      '한겨울 소포', '최대 네 명을 얼리고 주변에 얼음 조각을 흩뿌려요.', '#b8eeff'),
    weapon('mine', '깜짝 소포', '발밑에 소포를 내려놓아요. 접근한 적에게 폭발해요.', 'shield',
      '개봉 주의', '첫 폭발 뒤 작은 소포 두 개가 다시 터져요.', '#ff987f'),
    weapon('vortex', '돌개바람', '작은 회오리로 근처의 적을 한곳에 모아요.', 'magnet',
      '별빛 태풍', '회오리가 커지고 사라질 때 한 번 더 폭발해요.', '#93ffe2'),
    weapon('prism', '유리 펜촉', '부채꼴로 빛을 쏴요. 가까운 적일수록 여러 줄기가 맞아요.', 'focus',
      '수정 프리즘', '다섯 갈래 빛으로 더 넓은 범위를 공격해요.', '#ddbcff'),
    weapon('owl', '야간 배달부', '작은 동료가 곁에서 멀리 있는 적을 겨눠요.', 'speed',
      '쌍둥이 배달부', '반대편에 동료가 한 명 더 나타나요.', '#fff1b2')
  ]);
  const definitions = Object.freeze({...primaries, ...Object.fromEntries(supports.map(item => [item.id, item]))});
  const TAU = 2 * Math.PI;
  const sq = x => x * x;
  const dist2 = (a, b) => sq(a.x - b.x) + sq(a.y - b.y);
  const active = e => e.hp > 0 && e.spawnTime <= 0;
  const evolved = (s, id) => s.evolutions.some(e => e.id === id);
  const boost = s => s.surgeTime > 0;

  function upgradeText(id, level) {
    if (!Object.hasOwn(definitions, id) || !(level >= 1 && level < 5)) return '';
    return {
      ine:'우표 피해 +2 · 회전 속도 증가',
      jing:'기본 피해 +1 · 소인당 폭발 피해 +1',
      lilpa:'잉크 +0.32초 · 별똥별 피해 +2',
      jururu:level % 2 === 0 ? '튕기는 횟수 +1 · 피해 +1' : '편지 적중 피해 +1',
      gosegu:'발사 피해 +3 · 충돌 피해 +2',
      viichan:'정원 반경 +4 · 피해 +2',
      meteor:'별 하나당 충돌 피해 +4',
      bell:'음파 피해 +3',
      rail:'관통 피해 +3',
      snow:'정지 시간 +0.04초 · 피해 +3',
      mine:'소포 폭발 피해 +5',
      vortex:'회오리 타격당 피해 +1',
      prism:'중앙 빛 피해 +2 · 양옆 피해 +1',
      owl:'동료 한 명당 피해 +2'
    }[id];
  }

  // Each stage starts with fresh positions and no pending area damage.
  function reset(s) {
    s.weaponFX = [];
    s._weapons = {
      reach: 1, next: .35, secondary: .55, angle: 0, stretch: 0, forward: {x:0,y:0},
      last: {x:s.x, y:s.y}, crossing: 0, inkTick: 0, mileage: 0, trail: [], marks: [],
      hearts: [], clouds: [], gardens: [], gardenTick: 0, slow: false,
      zones: [], scenery: []
    };
  }

  function nearest(enemies, from, range, skip, farthest = false) {
    let chosen = null, best = farthest ? -1 : sq(range);
    for (const e of enemies) {
      if (!active(e) || skip?.includes(e.id)) continue;
      const d = dist2(from, e);
      if (d <= sq(range) && (farthest ? d > best : d < best)) {
        best = d;
        chosen = e;
      }
    }
    return chosen;
  }

  function inside(a, b, r) { return dist2(a, b) <= sq(r + b.radius); }
  function touchesLine(a, b, e, radius) {
    const dx = b.x - a.x, dy = b.y - a.y;
    const t = Math.max(0, Math.min(1, ((e.x-a.x)*dx + (e.y-a.y)*dy) / (dx*dx + dy*dy || 1)));
    return sq(e.x-a.x-t*dx) + sq(e.y-a.y-t*dy) <= sq(radius + e.radius);
  }

  // Transient flashes keep their original world coordinates. Continuous
  // attacks supply the exact points used by collision tests on this tick.
  function paint(s, id, kind, at, radius, duration = 0, end = null, angle = 0) {
    const fx = {id, kind, x:at.x, y:at.y, radius, color:definitions[id].color,
      angle, life:duration || 1, duration:duration || 1};
    if (end) { fx.x2 = end.x; fx.y2 = end.y; }
    if (duration) {
      const flashes = s._weapons.scenery;
      if (flashes.length >= 64) flashes.shift();
      flashes.push(fx);
    }
    s.weaponFX.push(fx);
    return fx;
  }

  function area(s, api, enemies, id, center, radius, power) {
    paint(s, id, 'burst', center, radius, .24);
    for (const e of enemies) {
      if (active(e) && inside(center, e, radius)) api.damage(s, e, power, id);
    }
  }

  // Leave the boss, elites and enemies with a promised charge lane in place.
  function movable(s, e) {
    return e !== s.boss && !e.elite && !s.hazards.some(h => h.charge && h.source === e.id);
  }
  function displace(s, e, dx, dy) {
    const {left, right, top, bottom} = s.arena.bounds;
    e.x = Math.max(left, Math.min(right, e.x + dx));
    e.y = Math.max(top, Math.min(bottom, e.y + dy));
  }

  function orbit(s, dt, api, enemies, w, level) {
    w.angle = (w.angle + (4.3 + level * .25) * dt) % TAU;
    w.stretch = Math.max(0, w.stretch - dt);
    const reach = w.reach, offset = 88 * Math.sin(w.stretch * Math.PI / .65);
    const center = {x:s.x + offset * w.forward.x, y:s.y + offset * w.forward.y};
    for (let i = 0; i < (boost(s) ? 2 : 1); i++) {
      const orbitRadius = (132 + i * 60) * reach;
      const size = (19 + level) * reach;
      const theta = i ? Math.PI / 2 - w.angle : w.angle;
      paint(s, s.member, 'ring', center, orbitRadius);
      for (const sign of [-1, 1]) {
        const stamp = paint(s, s.member, 'stamp', {
          x:center.x + sign * Math.cos(theta) * orbitRadius,
          y:center.y + sign * Math.sin(theta) * orbitRadius
        }, size, 0, null, theta + (sign < 0 ? Math.PI : 0) + (i ? -Math.PI/2 : Math.PI/2));
        for (const e of enemies) {
          if (active(e) && !(e._stampUntil > s.stageElapsed) && inside(stamp, e, size)) {
            e._stampUntil = s.stageElapsed + .32;
            api.damage(s, e, 6 + level * 2, s.member);
          }
        }
      }
    }
  }

  function clock(s, dt, api, enemies, w, level, evo) {
    const slowed = s.slowTime > 0, release = w.slow && !slowed;
    w.slow = slowed;
    if (w.next <= 0) {
      // Slow time winds several clocks in parallel and releases them together.
      const ids = [];
      for (let i = 0; i < 2 + Number(slowed) + Number(boost(s)); i++) {
        const e = nearest(enemies, s, 340 * w.reach, ids);
        if (!e) break;
        ids.push(e.id);
        let mark = w.marks.find(m => m.id === e.id);
        if (!mark) {
          mark = {id:e.id, stacks:0};
          w.marks.push(mark);
        }
        mark.stacks = Math.min(10, mark.stacks + 1);
        mark.fuse = 1;
        paint(s, s.member, 'link', s, 2, .14, e);
        api.damage(s, e, 2 + level, s.member);
      }
      w.next = ids.length ? (boost(s) ? .35 : .52) : .1;
    }
    for (let i = w.marks.length - 1; i >= 0; i--) {
      const m = w.marks[i], e = enemies.find(t => t.id === m.id);
      if (!e || !active(e)) { w.marks.splice(i, 1); continue; }
      m.fuse -= dt;
      if (slowed || (!release && m.stacks < 3 && m.fuse > 0)) {
        paint(s, s.member, 'clock', e, e.radius + 7, 0, null, TAU * m.stacks / 3);
        continue;
      }
      const charge = m.stacks * (3 + level);
      area(s, api, enemies, s.member, e, (evo ? 108 : 53) * w.reach, charge);
      if (evo) {
        const relay = nearest(enemies, e, 175 * w.reach, [e.id]);
        if (relay) {
          paint(s, s.member, 'link', e, 3, .22, relay);
          area(s, api, enemies, s.member, relay, 58 * w.reach, Math.ceil(charge * .55));
        }
      }
      w.marks.splice(i, 1);
    }
  }

  function contrail(s, dt, api, enemies, w, level, evo) {
    const radius = (24 + level * 2) * w.reach;
    w.crossing -= dt;
    for (const p of w.trail) p.life -= dt;
    while (w.trail.length && w.trail[0].life <= 0) w.trail.shift();
    if (dist2(s, w.last) >= sq(18)) {
      // Reward moving around a boss even when its body is outside the ink.
      // Momentum stores one spark at most, and standing still cannot fire it.
      w.mileage = Math.min(230, w.mileage + Math.sqrt(dist2(s, w.last)));
      if (w.mileage >= 210) {
        const target = s.boss && active(s.boss) && dist2(s.boss, w.last) <= sq(276 * w.reach)
          ? s.boss : nearest(enemies, w.last, 276 * w.reach);
        if (target) {
          w.mileage -= 210;
          paint(s, s.member, 'link', w.last, 3, .16, target);
          paint(s, s.member, 'star', target, 14, .18, null, Math.atan2(target.y-w.last.y,target.x-w.last.x));
          api.damage(s, target, 8 + level * 2, s.member);
        }
      }
      // Match only an actual crossing. Flying back along the very same line
      // still burns enemies, but cannot farm intersection explosions.
      if (evo && w.crossing <= 0 && w.trail.some(p =>
        p.duration - p.life >= .42 && intersects(w.last, s, p, p.end))) {
        area(s, api, enemies, s.member, s, 117 * w.reach, 13 + level * 3);
        w.crossing = .75;
      }
      const duration = 1.2 + (level - 1) * .32;
      w.trail.push({id:s.member, kind:'ink', x:w.last.x, y:w.last.y, x2:s.x, y2:s.y,
        end:{x:s.x,y:s.y}, radius, duration, life:duration, color:primaries.lilpa.color});
      w.last.x = s.x;
      w.last.y = s.y;
    }
    for (const p of w.trail) s.weaponFX.push(p);
    if ((w.inkTick -= dt) <= 0 && w.trail.length) {
      // A target can touch many adjacent segments, but takes damage once.
      for (const e of enemies) {
        if (active(e) && w.trail.some(p => touchesLine(p, p.end, e, radius))) {
          api.damage(s, e, (3 + level) * (boost(s) ? 2 : 1), s.member);
        }
      }
      w.inkTick = .3;
    }
  }

  function intersects(a, b, c, d) {
    const side = (p, q, r) => (q.x-p.x)*(r.y-p.y) - (q.y-p.y)*(r.x-p.x);
    const abC = side(a,b,c), abD = side(a,b,d);
    return abC !== abD && abC*abD <= 0 && side(c,d,a)*side(c,d,b) <= 0;
  }

  function sendHeart(s, w, enemies, evo) {
    const skip = [];
    for (let i = 0; i < (evo && s.magnetTime > 0 ? 2 : 1) && w.hearts.length < 10; i++) {
      const e = nearest(enemies, s, 365 * w.reach, skip) || nearest(enemies, s, 365 * w.reach);
      if (!e) return i > 0;
      skip.push(e.id);
      w.hearts.push({x:s.x, y:s.y + i * 18, id:e.id, hit:[], back:[], life:2.4});
    }
    return true;
  }

  function rebound(s, dt, api, enemies, w, level, evo) {
    if (w.next <= 0) w.next = sendHeart(s, w, enemies, evo) ? (boost(s) ? .64 : .86) : .1;
    for (let i = w.hearts.length - 1; i >= 0; i--) {
      const p = w.hearts[i];
      if ((p.life -= dt) <= 0) { w.hearts.splice(i, 1); continue; }
      let target = p.id && enemies.find(e => e.id === p.id && active(e));
      if (!target) { p.id = null; target = s; }
      const dx = target.x - p.x, dy = target.y - p.y, distance = Math.hypot(dx, dy) || 1;
      const t = Math.min(1, dt * 820 / distance);
      p.x += dx * t; p.y += dy * t;
      paint(s, s.member, 'heart', p, 11, 0, null, Math.atan2(dy, dx));
      const damage = 4 + level;
      if (target === s) {
        if (evo) {
          for (const e of enemies) {
            if (active(e) && !p.back.includes(e.id) && inside(p, e, 13)) {
              p.back.push(e.id);
              api.damage(s, e, damage, s.member);
            }
          }
        }
        if (distance < 15) w.hearts.splice(i, 1);
      } else if (inside(p, target, 9)) {
        p.hit.push(target.id);
        api.damage(s, target, damage, s.member);
        const next = p.hit.length < 2 + Math.ceil(level / 2)
          && nearest(enemies, target, 198 * w.reach, p.hit);
        p.id = next ? next.id : null;
        if (!next && !evo && p.hit.length === 1 && active(target)) {
          api.damage(s, target, damage, s.member);
        }
      }
    }
  }

  function cannon(s, dt, api, enemies, w, level, evo) {
    if (w.next <= 0) {
      const target = nearest(enemies, s, 325 * w.reach);
      w.next = target ? (boost(s) ? .43 : .85) : .1;
      if (target) {
        const angle = Math.atan2(target.y - s.y, target.x - s.x);
        paint(s, s.member, 'beam', s, 6, .12, target);
        paint(s, s.member, 'cloud', target, 32, .25, null, angle);
        // A cloud continues even if its first target is defeated on impact.
        w.clouds.push({x:target.x, y:target.y, victim:target.id, angle,
          speed:480, life:.29, hit:[target.id]});
        api.damage(s, target, 7 + level * 3, s.member);
      }
    }
    for (let i = w.clouds.length - 1; i >= 0; i--) {
      const p = w.clouds[i];
      if ((p.life -= dt) <= 0) { w.clouds.splice(i, 1); continue; }
      const dx = Math.cos(p.angle) * p.speed * dt, dy = Math.sin(p.angle) * p.speed * dt;
      p.x += dx; p.y += dy;
      const victim = enemies.find(t => t.id === p.victim && active(t));
      if (victim && movable(s, victim)) displace(s, victim, dx, dy);
      paint(s, s.member, 'cloud', p, 23, 0, null, p.angle);
      for (const e of enemies) {
        if (!active(e) || p.hit.includes(e.id) || !inside(p, e, 22 * w.reach)) continue;
        const power = 6 + level * 2;
        if (evo) {
          area(s, api, enemies, s.member, e, 72 * w.reach, power);
        } else {
          api.damage(s, e, power, s.member);
          if (victim) api.damage(s, victim, power, s.member);
        }
        p.victim = e.id;
        p.hit.push(e.id);
        p.life = evo && p.hit.length < 5 ? .2 : 0;
        break;
      }
    }
  }

  function plant(s, at, grown) {
    const w = s._weapons;
    if (w.gardens.length >= 4) w.gardens.shift();
    w.gardens.push({x:at.x, y:at.y, life:grown ? 3.5 : 2.6, grown});
  }

  function garden(s, dt, api, enemies, w, level, evo) {
    if (w.next <= 0) {
      const target = nearest(enemies, s, 335 * w.reach);
      if (target) plant(s, target, s.shieldTime > 0);
      w.next = target ? (boost(s) ? .67 : 1.22) : .12;
    }
    for (const p of w.gardens) p.life -= dt;
    while (w.gardens.length && w.gardens[0].life <= 0) w.gardens.shift();
    const hit = (w.gardenTick -= dt) <= 0;
    if (hit) w.gardenTick = .42;
    for (let i = 0; i < w.gardens.length; i++) {
      const p = w.gardens[i], previous = w.gardens[i-1];
      if (p.life <= 0) continue;
      const radius = ((p.grown || boost(s) ? 108 : 74) + level * 4) * w.reach;
      paint(s, s.member, 'bloom', p, radius);
      const connected = evo && previous && previous.life > 0;
      if (connected) paint(s, s.member, 'link', p, 6, 0, previous);
      if (!hit) continue;
      for (const e of enemies) {
        if (!active(e) || e._bloomAt === s.stageElapsed) continue;
        if (inside(p, e, radius) || (connected && touchesLine(p, previous, e, 12))) {
          e._bloomAt = s.stageElapsed;
          api.damage(s, e, 4 + 2 * level + (p.grown ? 3 : 0) + (boost(s) ? 3 : 0), s.member);
        }
      }
    }
  }

  const signatures = {ine:orbit, jing:clock, lilpa:contrail, jururu:rebound, gosegu:cannon, viichan:garden};

  function ray(s, api, enemies, start, angle, length, width, power) {
    const end = {x:start.x + length * Math.cos(angle), y:start.y + length * Math.sin(angle)};
    paint(s, s.support, 'beam', start, width, .2, end, angle);
    for (const e of enemies) {
      if (active(e) && touchesLine(start, end, e, width)) api.damage(s, e, power, s.support);
    }
  }

  function owl(s, sign) {
    const angle = s.stageElapsed * 2 + (sign < 0 ? Math.PI : 0);
    return {x:s.x + Math.cos(angle) * 76, y:s.y - 37 + Math.sin(angle) * 42};
  }

  // Companion abilities have their own rhythm. Missile, field and trap
  // positions persist independently of where the courier moves next.
  function castSupport(s, api, enemies, w, level, evo) {
    const id = s.support, reach = w.reach;
    const target = nearest(enemies, s, 365 * reach);
    if (!target && id !== 'mine' && id !== 'owl') return .1;
    const theta = target ? Math.atan2(target.y - s.y, target.x - s.x) : 0;
    switch (id) {
      case 'meteor': {
        for (let i = 0; i < (evo ? 3 : 1); i++) {
          const side = i === 0 ? 0 : i === 1 ? 1 : -1;
          w.zones.push({x:target.x - Math.sin(theta) * side * 112 * reach, y:target.y + Math.cos(theta) * side * 112 * reach,
            radius:(side ? 60 : 86) * reach, life:side ? .53 : .32, power:(side ? 7 : 11) + 4 * level});
        }
        return 1.55;
      }
      case 'bell': {
        w.zones.push({x:s.x, y:s.y, radius:0, returning:false, hit:[], life:2.1});
        return 1.42;
      }
      case 'rail': {
        ray(s, api, enemies, s, theta, 455 * reach, 10 * reach, 8 + 3 * level);
        if (evo) {
          const half = 169 * reach;
          const from = {x:target.x + Math.sin(theta)*half, y:target.y - Math.cos(theta)*half};
          ray(s, api, enemies, from, theta + Math.PI/2, 2*half, 8 * reach, 4 + 2 * level);
        }
        return 1.16;
      }
      case 'snow': {
        const hit = [];
        for (let i = 0; i < (evo ? 4 : 2); i++) {
          const e = nearest(enemies, s, 365 * reach, hit);
          if (!e) break;
          hit.push(e.id);
          paint(s, id, 'link', s, 3, .18, e);
          paint(s, id, 'star', e, e.radius+8, .33);
          if (movable(s, e)) e.stunTime = Math.max(e.stunTime, .25 + .04 * level);
          api.damage(s, e, 6 + 3*level, id);
          if (evo) area(s, api, enemies, id, e, 60*reach, 2 + level);
        }
        return 1.3;
      }
      case 'mine':
        w.zones.push({x:s.x, y:s.y, life:4.2});
        return 1.15;
      case 'vortex':
        w.zones.push({x:target.x, y:target.y, radius:(evo ? 138 : 98) * reach, life:1.45, next:0});
        return 2.12;
      case 'prism':
        for (let i = evo ? -2 : -1; i <= (evo ? 2 : 1); i++) {
          ray(s, api, enemies, s, theta + .25 * i, 365 * reach, 5 * reach, i ? 2 + level : 5 + 2*level);
        }
        return 1.12;
      case 'owl': {
        for (const sign of evo ? [1, -1] : [1]) {
          const from = owl(s, sign);
          const e = nearest(enemies, from, 475*reach, null, true);
          if (!e) continue;
          paint(s, id, 'link', from, 3, .14, e);
          api.damage(s, e, 4 + 2*level, id);
        }
        return .76;
      }
    }
  }

  function advanceZone(s, dt, api, enemies, w, p, level, evo) {
    const id = s.support, reach = w.reach;
    p.life -= dt;
    switch (id) {
      case 'meteor': {
        paint(s, id, 'star', {x:p.x, y:p.y - p.life * 575}, 18, 0, null, Math.PI/2);
        paint(s, id, 'ring', p, p.radius);
        if (p.life <= 0) area(s, api, enemies, id, p, p.radius, p.power);
        break;
      }
      case 'bell': {
        p.radius += (p.returning ? -1 : 1) * dt * 410 * reach;
        if (p.radius >= 350 * reach && !p.returning) {
          if (!evo) p.life = 0;
          else { p.returning = true; p.hit.length = 0; }
        }
        if (p.radius <= 0) { p.life = 0; break; }
        paint(s, id, 'ring', p, p.radius);
        for (const e of enemies) {
          if (!active(e) || p.hit.includes(e.id)) continue;
          const edge = e.radius + 10 * reach;
          if (inside(p, e, p.radius + 10*reach) && dist2(p, e) >= sq(Math.max(0, p.radius-edge))) {
            p.hit.push(e.id);
            api.damage(s, e, (p.returning ? 3 : 7) + 3 * level, id);
          }
        }
        break;
      }
      case 'mine': {
        if (p.echo) {
          paint(s, id, 'trap', p, 11);
          if (p.life <= 0) area(s, api, enemies, id, p, 83 * reach, 6 + 2 * level);
        } else if (p.life <= 0 || enemies.some(e => active(e) && inside(p, e, 60*reach))) {
          area(s, api, enemies, id, p, 114 * reach, 11 + 5 * level);
          p.life = 0;
          if (evo) {
            for (const sign of [-1, 1]) {
              w.zones.push({x:p.x + 82 * sign, y:p.y, life:.35, echo:true});
            }
          }
        } else paint(s, id, 'trap', p, 18);
        break;
      }
      case 'vortex': {
        paint(s, id, 'wind', p, p.radius, 0, null, s.stageElapsed * 6);
        p.next -= dt;
        for (const e of enemies) {
          if (!active(e) || !inside(p, e, p.radius)) continue;
          if (movable(s, e)) {
            const pull = Math.min(1, dt * 1.42);
            displace(s, e, (p.x-e.x) * pull, (p.y-e.y) * pull);
          }
          if (p.next <= 0) api.damage(s, e, 2 + level, id);
        }
        if (p.next <= 0) p.next = .33;
        if (p.life <= 0 && evo) area(s, api, enemies, id, p, p.radius, 6 + 3 * level);
        break;
      }
    }
  }

  function companion(s, dt, api, enemies, w, level, evo) {
    if (s.support === 'owl') {
      paint(s, 'owl', 'star', owl(s, 1), 13);
      if (evo) paint(s, 'owl', 'star', owl(s, -1), 13);
    }
    w.secondary -= dt * (boost(s) ? 1.28 : 1);
    if (w.secondary <= 0) w.secondary = castSupport(s, api, enemies, w, level, evo);
    for (let i = w.zones.length - 1; i >= 0; i--) {
      const p = w.zones[i];
      advanceZone(s, dt, api, enemies, w, p, level, evo);
      if (p.life <= 0) w.zones.splice(i, 1);
    }
  }

  function tick(s, dt, api) {
    const w = s._weapons, enemies = s.boss ? [...s.enemies, s.boss] : s.enemies;
    w.reach = 1 + .12 * api.rank(s, 'reach');
    w.next -= dt;
    s.weaponFX.length = 0;
    for (let i = w.scenery.length - 1; i >= 0; i--) {
      const fx = w.scenery[i];
      fx.life -= dt;
      if (fx.life <= 0) w.scenery.splice(i, 1);
      else s.weaponFX.push(fx);
    }
    signatures[s.member](s, dt, api, enemies, w, s.weaponLevel, evolved(s, s.member));
    if (s.support) companion(s, dt, api, enemies, w, s.supportLevel, evolved(s, s.support));
  }

  function onAction(s, action, api) {
    const w = s._weapons;
    if (action === 'surge') {
      w.next = w.secondary = 0;
      if (s.member === 'lilpa') s.dashCooldown = 0;
    }
    if (action === 'pickup') {
      if (s.member === 'ine' && evolved(s, s.member)) {
        w.stretch = .65;
        w.forward = {...s.dir};
      }
      if (s.member === 'jururu' && boost(s)) {
        sendHeart(s, w, s.boss ? [...s.enemies, s.boss] : s.enemies, evolved(s, s.member));
      }
    }
    if (action === 'dash' && s.member === 'lilpa' && boost(s)) {
      const enemies = s.boss ? [...s.enemies, s.boss] : s.enemies;
      const radius = 90 * w.reach;
      for (let i = 0; i < w.trail.length; i += 4) paint(s, s.member, 'burst', w.trail[i], radius, .32);
      for (const e of enemies) {
        if (active(e) && w.trail.some(p => touchesLine(p, p.end, e, radius))) {
          api.damage(s, e, 20 + s.weaponLevel * 5, s.member);
        }
      }
      w.trail.length = 0;
    }
    if (action === 'skill' && s.member === 'viichan') {
      for (const p of w.gardens) p.grown = true;
      plant(s, s, true);
      w.gardenTick = 0;
    }
  }

  global.CourierWeapons = Object.freeze({primaries, supports, reset, tick, onAction, upgradeText});
})(globalThis);
