// Shared 30 Hz simulated player for regression tests and the balance report.
// Only the public input methods change engine state.
import '../fangames/engine.js';

const Engine = globalThis.CourierEngine;

export function steerCourier(state) {
  const target = state.cargo >= state.required ? state.beacon : state.stars.filter(o=>o.availableAt<=state.elapsed).toSorted((a, b) => Math.hypot(a.x - state.x, a.y - state.y) - Math.hypot(b.x - state.x, b.y - state.y))[0];
  const dx = target.x - state.x, dy = target.y - state.y;
  const distance = Math.hypot(dx, dy) || 1;
  let ix = dx / distance, iy = dy / distance, closestEnemy = Infinity, dodge = false;
  if(state.boss) {
    const bx=state.boss.x-state.x,by=state.boss.y-state.y,range=Math.hypot(bx,by)||1;
    if(state.cargo>=state.required || range<255) {
      const radial=Math.max(-1,Math.min(1,(range-185)/65));
      ix=(bx*radial-by*.55)/range; iy=(by*radial+bx*.55)/range;
    }
  }
  // A simple player follows letters, steers around nearby active enemies,
  // and uses the two advertised controls; no simulation state is bypassed.
  for (const enemy of state.enemies) {
    if (enemy.spawnTime > 0 || enemy.stunTime > 0) continue;
    const ex = state.x - enemy.x, ey = state.y - enemy.y;
    const gap = Math.hypot(ex, ey) || 1;
    closestEnemy = Math.min(closestEnemy, gap);
    if (gap < 67) {
      ix += ex / gap * (67 - gap) / 32;
      iy += ey / gap * (67 - gap) / 32;
    }
  }
  for(const h of state.hazards) {
    const ex=state.x-h.x,ey=state.y-h.y,gap=Math.hypot(ex,ey)||1;
    if(h.kind==='circle' && gap<h.radius+38 && h.delay<.7) { ix+=ex/gap*2.2; iy+=ey/gap*2.2; }
    if(h.kind==='ring' && h.delay<.3 && gap>=h.innerRadius-12 && gap<h.radius+65) {
      ix=ex/gap; iy=ey/gap;
      dodge=true;
    }
    if(h.kind==='line') {
      const side=-ex*Math.sin(h.angle)+ey*Math.cos(h.angle),ahead=ex*Math.cos(h.angle)+ey*Math.sin(h.angle);
      if(ahead>0 && ahead<h.length && Math.abs(side)<h.width/2+30) {
        ix-=Math.sin(h.angle)*Math.sign(side||1)*2; iy+=Math.cos(h.angle)*Math.sign(side||1)*2;
      }
    }
  }
  if (state.skillCooldown === 0 && (dodge || closestEnemy < 130 || ['jururu', 'lilpa'].includes(state.member) || state.hearts < 3)) Engine.skill(state);
  Engine.update(state, 1/30, { x: ix, y: iy });
  if (state.dashCooldown === 0 && (dodge || (!state.boss && (closestEnemy < 85 || distance > 150)))) Engine.dash(state);
}
