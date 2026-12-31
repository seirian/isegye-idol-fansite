// Deterministic player for campaign + browser regression checks. Only uses
// visible battle information and actions that the production UI offers.
import { combatDevices, combatSupports } from '../rpg/combat.js';
import { tacticalBoard, tacticalStep, tacticalActive, tacticalTarget, tacticalApproach, tacticalRange } from '../rpg/tactics.js';

export function combatPlan(state) {
  const b=state.battle, f=b.field, board=tacticalBoard(state), actor=tacticalActive(state);
  const dist=p=>Math.abs(actor.x-p.x)+Math.abs(actor.y-p.y);
  const play=move=>({type:'battle',move});
  const use=d=>({type:'tactic',command:d.ready ? 'use' : 'approach',id:d.id});
  const all=combatDevices(state), bell=all.find(d=>d.id==='bell' && d.ready);
  const sites=all.filter(d=>d.id!=='bell');
  const n=f.lit.length;
  const protect=board===9 || ([1,12,13].includes(board) && !f.stage);
  const required=[1,12].includes(board) ? 2 : sites.length;
  const completed=protect ? n>=required : board===0 ? n>0 : sites.every(d=>d.done);
  const endangered=sites.find(d=>d.done && d.threatened);
  if (protect && completed && bell && endangered) return use(bell);
  if (board===0 && n && !f.stage) return bell ? use(bell) : play('defend');
  if (board===5 && n===2 && !f.echo.hp && !f.stage) return play('cheer');
  if (board===11 && f.stage) return play(f.guard ? 'cheer' : 'defend');
  if (!completed && (!f.stage || board===6 || board===9)) {
    const can=sites.filter(d=>!d.done && (d.ready || d.approach)).sort((a,b)=>dist(a)-dist(b));
    if (can.length) return use(can[0]);
  }
  if (protect && endangered && !f.guard) {
    const dest=tacticalStep(state,endangered,0);
    if (dest) return {type:'tactic',command:'move',...dest};
    return play('defend');
  }
  if (protect || (!completed && !f.stage)) return play(f.guard ? 'cheer' : 'defend');
  const target=board===5 && f.echo.hp ? 'echo' : 'leader';
  if (f.target!==target) return {type:'tactic',command:'target',id:target};
  const light=f.stage && [1,12].includes(board);
  if (light && state.player.focus<2) return play('cheer');
  const skill=combatSupports(state).find(m=>m.available && !m.guest && m.id!=='ine' && (!light || m.id==='jingburger'));
  if (skill && tacticalApproach(state,4)) return {type:'support',id:skill.id};
  if (tacticalApproach(state,tacticalRange(actor))) return play('attack');
  const dest=tacticalStep(state,tacticalTarget(state),tacticalRange(actor));
  if (dest) return {type:'tactic',command:'move',...dest};
  return play('defend');
}
