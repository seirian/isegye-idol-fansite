/* A camera onto the same world used for movement, targeting and hit tests. */
(function (global) {
  'use strict';

  const E = global.CourierEngine;
  const TAU = Math.PI * 2;
  const clamp = (n, low, high) => Math.max(low, Math.min(high, n));
  const portraits = ['ine','jing','lilpa','jururu','gosegu','viichan'];
  const accents = [
    '#ffd79c', '#f2e9a6', '#a7efd0', '#ffc68c', '#89f3cc',
    '#dbb7fc', '#c3caff', '#f8c68e', '#95def4', '#ffe3b4'
  ];
  const bodyFont = '"Gowun Dodum","Malgun Gothic",sans-serif';
  const displayFont = '"Jua","Gowun Dodum",sans-serif';

  function getCamera(state, aspect, compact = false) {
    const arena = state.arena || E.ARENA;
    // Preserve square world units even on ultrawide or portrait viewports.
    const height = Math.min(compact ? 485 : 620, arena.height, arena.width / aspect);
    const width = height * aspect;
    return {
      width, height,
      x:clamp(state.x-width/2,0,arena.width-width),
      y:clamp(state.y-height*.54,0,arena.height-height)
    };
  }
  function oval(g,x,y,rx,ry,fill) {
    g.beginPath();g.ellipse(x,y,rx,ry,0,0,TAU);g.fillStyle=fill;g.fill();
  }
  function stroke(g,color,thickness,points) {
    g.beginPath();g.moveTo(points[0],points[1]);
    for(let i=2;i<points.length;i+=2)g.lineTo(points[i],points[i+1]);
    g.strokeStyle=color;g.lineWidth=thickness;g.stroke();
  }
  function polygon(g,color,points) {
    g.beginPath();g.moveTo(points[0],points[1]);
    for(let i=2;i<points.length;i+=2)g.lineTo(points[i],points[i+1]);
    g.closePath();g.fillStyle=color;g.fill();
  }
  function star(g,x,y,r,color,points=4) {
    const corners=[];
    for(let i=0;i<points*2;i++) {
      const a=i*Math.PI/points-Math.PI/2, dist=i%2?r*.38:r;
      corners.push(x+Math.cos(a)*dist,y+Math.sin(a)*dist);
    }
    polygon(g,color,corners);
  }
  function glow(g,x,y,r,color) {
    const fill=g.createRadialGradient(x,y,0,x,y,r);
    fill.addColorStop(0,color);fill.addColorStop(1,color.slice(0,7)+'00');
    g.fillStyle=fill;g.fillRect(x-r,y-r,r*2,r*2);
  }
  function roundBox(g,x,y,w,h,r,fill) {
    g.beginPath();g.roundRect(x,y,w,h,r);g.fillStyle=fill;g.fill();
  }
  function text(g,value,x,y,size,color='#fdf8df',align='center',weight=700,font=bodyFont) {
    g.font=weight+' '+size+'px '+font;
    g.textAlign=align;g.textBaseline='middle';g.fillStyle=color;g.fillText(value,x,y);
  }
  function sprite(g, art, index, x, y, width, height=width, flip=false, cols=3, rows=2) {
    if(!art)return;
    const sw=art.naturalWidth/cols, sh=art.naturalHeight/rows;
    g.save();g.translate(x,y);if(flip)g.scale(-1,1);
    g.drawImage(art,(index%cols)*sw,Math.floor(index/cols)*sh,sw,sh,-width/2,-height/2,width,height);
    g.restore();
  }
  function inView(camera,p,padding=130) {
    return p.x>=camera.x-padding && p.x<=camera.x+camera.width+padding &&
      p.y>=camera.y-padding && p.y<=camera.y+camera.height+padding;
  }
  function drawField(g, image, arena, cam) {
    // Sample the same painting in the field and the overview. Every image edge
    // maps to its corresponding world edge and no neighbouring scene is loaded.
    const sx=image.naturalWidth/arena.width, sy=image.naturalHeight/arena.height;
    g.imageSmoothingEnabled=true;
    g.drawImage(image,cam.x*sx,cam.y*sy,cam.width*sx,cam.height*sy,
      cam.x,cam.y,cam.width,cam.height);

    // A quiet brass inlay shows where the playable ground actually ends.
    const b=arena.bounds;
    if(!b || (cam.x>b.left && cam.y>b.top &&
       cam.x+cam.width<b.right && cam.y+cam.height<b.bottom)) return;
    g.save();
    g.beginPath();g.rect(cam.x,cam.y,cam.width,cam.height);
    g.rect(b.left,b.top,b.right-b.left,b.bottom-b.top);
    g.fillStyle='#18172824';g.fill('evenodd');
    g.strokeStyle='#3e354a80';g.lineWidth=3;
    g.strokeRect(b.left,b.top,b.right-b.left,b.bottom-b.top);
    g.strokeStyle='#ffe3a8a6';g.lineWidth=1.2;
    g.setLineDash([14,8]);g.strokeRect(b.left,b.top,b.right-b.left,b.bottom-b.top);
    g.restore();
  }

  function drawStop(g,s) {
    const p=s.beacon;
    const full=s.cargo>=s.required && !s.boss;
    const tint=full?'#a6ffd5':accents[s.stage];
    glow(g,p.x,p.y,full?90:65,tint+(full?'56':'30'));
    // The delivery ring matches the simulation's interaction radius.
    g.save();g.strokeStyle=tint+'d9';g.lineWidth=2.3;
    if(!full)g.setLineDash([4,6]);
    g.beginPath();g.arc(p.x,p.y,p.radius,0,TAU);g.stroke();g.restore();
    if(full) {
      for(let i=0;i<8;i++) {
        const angle=i*TAU/8;
        star(g,p.x+Math.cos(angle)*p.radius,p.y+Math.sin(angle)*p.radius,3.6,tint);
      }
    }
  }

  function mailbox(g,art,s) {
    const p=s.beacon, tint=accents[s.stage];
    oval(g,p.x,p.y+4,26,8,'#18213c69');
    sprite(g,art.items,5,p.x,p.y-32,83);
    if(s.cargo>=s.required && !s.boss)star(g,p.x+24,p.y-61,7,'#fff7bb');
    const label=E.ROUTES[s.stage].name;
    g.font='14px '+displayFont;
    const width=g.measureText(label).width+24, top=p.y-100;
    roundBox(g,p.x-width/2,top,width,21,6,'#1a3049ed');
    text(g,label,p.x,top+10,14,'#fff3d7','center',400,displayFont);
    polygon(g,tint,[p.x-4,top+21,p.x+4,top+21,p.x,top+26]);
  }

  // Tint the ground before drawing the actors. The second pass preserves the
  // exact strike boundary over busy swarms without painting over their faces.
  function drawHazard(g,h,outline) {
    const waiting=h.delay>0, progress=clamp(1-h.delay/h.windup,0,1);
    const edge=waiting?'#ffb789':'#fff2d8';
    g.save();g.translate(h.x,h.y);
    g.beginPath();
    if(h.kind==='line') {
      g.rotate(h.angle);g.rect(0,-h.width/2,h.length,h.width);
    } else {
      g.arc(0,0,h.radius,0,TAU);
      if(h.kind==='ring' && h.innerRadius>0){g.moveTo(h.innerRadius,0);g.arc(0,0,h.innerRadius,0,TAU,true);}
    }
    if(!outline) {
      g.fillStyle=waiting?'#b209393c':'#ff21547d';g.fill('evenodd');
      if(h.kind==='line') {
        g.fillStyle='#ff53644d';g.fillRect(0,-h.width/2,h.length*progress,h.width);
        for(let x=18;x<h.length-8;x+=42)stroke(g,edge,2.5,[x,-6,x+7,0,x,6]);
        if(h.pattern==='spring')stroke(g,'#fff2c3',2,[9,6,13,-6,17,6,21,-6,25,6]);
        if(h.pattern==='echo')stroke(g,edge,1.4,[3,-h.width/2+5,h.length-3,-h.width/2+5]);
      } else {
        const markerY=h.kind==='ring'?-(h.radius-12):0;
        if(h.pattern==='echo')arc(g,0,0,h.radius-7,0,TAU,edge,1);
        roundBox(g,-7,markerY-10,14,18,4,'#511933');
        text(g,'!',0,markerY,14,edge);
      }
    } else {
      g.lineJoin='round';
      g.strokeStyle=waiting?'#51132bc9':'#c5003a';g.lineWidth=waiting?5:7;g.stroke();
      if(waiting)g.setLineDash([8,5]);
      g.strokeStyle=edge;g.lineWidth=2;g.stroke();g.setLineDash([]);
      if(waiting && h.kind==='line') {
        const front=progress*h.length;
        for(const side of [-1,1]){
          const y=side*h.width/2;
          stroke(g,'#ff6d71',3.5,[0,y,front,y]);
          stroke(g,'#fff4c5',1.4,[0,y,front,y]);
        }
        stroke(g,'#fff4c5',2,[front,-h.width/2+2,front,h.width/2-2]);
      } else if(waiting) {
        litArc(g,0,0,h.radius,-Math.PI/2,-Math.PI/2+TAU*progress,'#fff4c5','#ff5665',1.9);
      }
    }
    g.restore();
  }

  function drawAnchor(g,s) {
    const a=s.anchor;
    const aligned=s.hazards.some(h=>{
      if(!h.charge || h.source!==s.boss?.id)return false;
      const dx=a.x-h.x,dy=a.y-h.y,c=Math.cos(h.angle),sn=Math.sin(h.angle);
      const t=clamp(dx*c+dy*sn,0,h.length);
      return Math.hypot(dx-t*c,dy-t*sn)<a.radius+s.boss.radius;
    });
    const tint=aligned?'#ffdf73':'#8dfbff';
    g.save();g.translate(a.x,a.y);
    oval(g,0,0,a.radius,a.radius,'#14203499');
    litArc(g,0,0,a.radius,0,TAU,tint,'#1c2240',2);
    g.scale(a.radius/36,a.radius/36);
    g.lineCap='round';g.lineJoin='round';
    for(const [color,width] of [['#1b2845',9],[tint,4]]) {
      arc(g,0,-16,6,0,TAU,color,width);
      stroke(g,color,width,[0,-10,0,20]);stroke(g,color,width,[-10,-5,10,-5]);
      curve(g,color,width,()=>{
        g.moveTo(-19,4);g.quadraticCurveTo(-17,16,0,20);g.quadraticCurveTo(17,16,19,4);
      });
      for(const side of [-1,1])stroke(g,color,width,[14*side,8,19*side,2,23*side,9]);
    }
    if(aligned)for(const side of [-1,1])star(g,side*32,-17,8,'#fff9c5');
    g.restore();
  }
  function hpBar(g,x,y,w,hp,max,tint) {
    roundBox(g,x-w/2,y,w,5,2,'#152037e6');
    const amount=(w-2)*clamp(hp/max,0,1);
    if(amount>.5)roundBox(g,x-w/2+1,y+1,amount,3,1,tint);
  }
  function parcel(g,e,bob) {
    // Two little stowaways peek out as the wax seal gives way.
    g.save();g.scale(e.radius/22,e.radius/22);g.translate(0,bob);
    const split=clamp(1-e.hp/e.maxHp,0,1),lift=Math.max(0,(split-.20)*9);
    const paper=g.createLinearGradient(-17,-24,13,1);
    paper.addColorStop(0,'#efcb88');paper.addColorStop(1,'#b17a54');
    polygon(g,'#43354b',[-23,-27,0,-37,22,-29,22,-2,1,7,-22,-1]);
    polygon(g,paper,[-20,-25,1,-18,1,4,-20,-3]);
    polygon(g,'#98704e',[2,-18,19,-26,19,-4,2,3]);
    polygon(g,'#38293e',[-21,-28,0,-36,20,-29,1,-19]);
    if(lift>1) {
      oval(g,-5,-26,5,4,'#70558b');oval(g,5,-27,5,4,'#72558b');
      oval(g,-6,-25,1.9,1.1,'#ffce77');oval(g,5,-26,1.9,1.1,'#ffce77');
    }
    g.save();g.translate(0,-lift);
    polygon(g,'#65485a',[-24,-29,-1,-39,23,-31,21,-25,0,-17,-23,-24]);
    polygon(g,'#f1d19a',[-22,-29,-1,-37,20,-30,0,-22]);
    polygon(g,'#d19c66',[-22,-28,0,-21,0,-19,-21,-25]);
    polygon(g,'#b8865b',[1,-21,20,-29,20,-26,1,-19]);
    polygon(g,'#9a4856',[-15,-32,-10,-34,13,-26,8,-24]);
    polygon(g,'#bf6261',[-12,-23,8,-34,13,-33,-6,-21]);
    stroke(g,'#f1a28b',1.5,[-10,-32,-2,-29,10,-26]);
    // Hand-tied cord, with asymmetric loops and trailing ends.
    g.beginPath();g.moveTo(0,-29);g.bezierCurveTo(-18,-43,-16,-19,-1,-28);
    g.bezierCurveTo(11,-46,18,-29,1,-28);
    g.lineWidth=2.8;g.strokeStyle='#83523f';g.stroke();g.lineWidth=1.1;g.strokeStyle='#f6c986';g.stroke();
    stroke(g,'#936546',2,[-1,-28,-4,-25,-10,-21]);stroke(g,'#f5cb86',1.5,[0,-29,5,-22,9,-22]);
    g.restore();
    polygon(g,'#a94e53',[-12,-22,-6,-20,-6,1,-12,-1]);
    polygon(g,'#a25951',[8,-20,12,-22,12,-2,8,0]);
    polygon(g,'#fff0c0',[6,-16,15,-19,16,-13,7,-10]);
    stroke(g,'#765153',1,[8,-14,13,-16]);
    oval(g,-6,-10,6.8,6,'#8d3547');oval(g,-6,-11,5.7,5.3,'#d6635c');
    star(g,-6,-11,3.5,'#ffce8a',5);
    if(split>.48)stroke(g,'#552e40',1.5,[-4,-16,-7,-12,-4,-10,-8,-5]);
    g.restore();
  }
  function interceptor(g,s,e,warning,bob) {
    const a=warning ? warning.angle : Math.atan2(s.y-e.y,s.x-e.x);
    const charging=warning && warning.delay>0;
    g.save();g.scale(e.radius/17,e.radius/17);
    g.translate(0,-9+bob*.5);g.rotate(a);
    if(warning) {
      const tail=charging?8+14*(1-warning.delay/warning.windup):31;
      polygon(g,charging?'#ffc36bb8':'#9ceeecc2',[-10,-4,-tail-14,0,-10,4]);
      stroke(g,'#fff2b0',1.7,[-12,0,-tail-5,0]);
    }
    // Folded air-mail wings, red/teal postage stripes and a sharply pointed nose.
    polygon(g,'#27384e',[-17,-4,-21,-19,7,-9,23,-1,24,2,7,7,-19,19,-14,5,-21,4]);
    polygon(g,'#e1efdd',[-17,-16,7,-7,20,0,-9,-2]);
    polygon(g,'#99cbc9',[-17,15,-9,2,20,1,6,6]);
    polygon(g,'#478891',[-14,-15,-9,-14,1,-5,-3,-6]);
    polygon(g,'#ea8b80',[-9,-13,-6,-12,4,-4,1,-4]);
    polygon(g,'#44838d',[-12,12,-7,10,0,4,-4,5]);
    polygon(g,'#cd746f',[-7,10,-3,8,4,3,1,4]);
    polygon(g,'#f9edc6',[-17,-3,10,-4,22,1,6,3,-14,3]);
    polygon(g,'#88ada9',[-16,3,20,1,6,5,-10,6]);
    polygon(g,'#df8a75',[14,-2,21,1,13,1]);
    oval(g,5,-1.8,1.8,1.2,'#344a60');
    star(g,-8,-8,3,'#e6aa63',5);
    if(charging)star(g,22,0,3.5,'#fff4bd');
    g.restore();
  }
  function championCrest(g,e,size,elapsed) {
    const gold=e.treasure;
    const color=gold?'#ffdc76':'#ff708f';
    const y=-size*.82-4;
    hpBar(g,0,y,size*.78,e.hp,e.maxHp,color);
    g.save();g.translate(0,y-11);
    if(gold) {
      if(e.expires>elapsed) {
        const remaining=(e.expires-elapsed)/7,start=-Math.PI/2;
        arc(g,0,0,13,start,start+TAU,'#362440',3);
        arc(g,0,0,13,start,start+TAU*remaining,remaining<.25?'#ff9789':color,2);
      }
      polygon(g,'#533044',[0,-13,13,0,0,12,-13,0]);
      polygon(g,color,[0,-10,10,0,0,9,-10,0]);
      star(g,0,0,7,'#fffce3');
      for(const side of [-1,1])star(g,16*side,0,4,color);
    } else {
      polygon(g,'#411833',[-13,-7,-6,-3,0,-12,6,-3,13,-7,10,8,-10,8]);
      polygon(g,color,[-10,-3,-5,0,0,-8,5,0,10,-3,8,5,-8,5]);
      star(g,0,0,4,'#fff1c4');
    }
    g.restore();
  }
  function hitSpark(g,e,size) {
    // A short highlight tied to the target. Use unfiltered geometry so that a
    // full wave can take a hit without creating one offscreen canvas per mob.
    const fade=clamp(e.flash/.11,0,1);
    g.save();g.translate(0,-size*.32);g.globalAlpha=fade;
    g.rotate(e.id*2.4);
    const r=e.radius;
    oval(g,0,0,r*.9,r*.9,'#fffadc60');
    star(g,0,0,r*1.45,'#fffbe6');
    for(let i=0;i<4;i++) {
      const x=r*(1.25+.65*(1-fade));
      polygon(g,'#ffe192',[x,-2,x+r*.55,0,x,2]);
      g.rotate(Math.PI/2);
    }
    g.restore();
  }
  function drawEnemy(g,art,s,e,time,isBoss,reduced,cast) {
    const bossIndex=['warden','siren','regent'].indexOf(e.kind);
    const isBat=e.kind==='mote' || e.kind==='hex';
    const color=isBoss?['#ff997e','#9fe8ff','#d4abff'][bossIndex]:({brute:'#ffbc82',hex:'#edaae8',mote:'#aab6ff',jelly:'#e5add7',parcel:'#e5ae73',interceptor:'#a1dedb'}[e.kind]||'#eac2db');
    const size=isBoss?e.radius*3.5:e.radius*(isBat?3.6:3.15);
    const bob=reduced?0:Math.sin(time*(isBat?5:3)+(e.id||0))*2;
    g.save();g.translate(e.x,e.y);
    if(e.spawnTime>0) {
      g.strokeStyle=color;g.lineWidth=1.8;g.setLineDash([5,6]);g.beginPath();g.arc(0,0,e.radius+7,0,TAU);g.stroke();g.setLineDash([]);
      g.globalAlpha=.52;
    }
    oval(g,0,2,e.radius,Math.max(4,e.radius*.35),'#0d173b75');
    if(e.elite || e.treasure) {
      const tint=e.treasure?'#ffdc76':'#ff708f';
      glow(g,0,-size*.3,size*.77,tint+'86');
      for(let i=0;i<4;i++) {
        const a=i*TAU/4+time;
        litArc(g,0,0,e.radius+5,a,a+1.08,tint,'#3a2248',2);
      }
    }
    const warning=s.hazards.find(h=>h.source===e.id && h.charge);
    if(isBoss || warning || Math.hypot(s.x-e.x,s.y-e.y)<100) {
      // Attacks and body contact use a circular ground footprint. Wings and
      // raised heads can extend beyond it without increasing the damage area.
      g.strokeStyle=color+'ac';g.lineWidth=1.35;g.beginPath();g.arc(0,0,e.radius,0,TAU);g.stroke();
    }
    if(e.kind==='hex') {
      g.save();g.translate(0,-size*.34);g.rotate(time*.24);
      for(let i=0;i<4;i++){
        polygon(g,color,[-3,-size*.56,0,-size*.65,3,-size*.56,0,-size*.49]);g.rotate(Math.PI/2);
      }
      g.restore();
    }
    if(isBoss && art.bosses) {
      // Each boss cell is square on a horizontal triptych. Keep its source aspect.
      const ratio=(art.bosses.naturalWidth/3)/art.bosses.naturalHeight;
      const h=size*1.13, w=h*ratio;
      sprite(g,art.bosses,bossIndex,0,-h*.41+bob,w,h,false,3,1);
    } else if(e.kind==='parcel') {
      parcel(g,e,bob);
    } else if(e.kind==='interceptor') {
      interceptor(g,s,e,warning,bob);
    } else {
      sprite(g,art.items,isBat?2:1,0,-size*.31+bob,size);
      if(e.kind==='brute') {
        for (const side of [-1,1]) {
          g.save();g.scale(side,1);
          polygon(g,'#714659',[size*.12,-size*.62,size*.3,-size*.74,size*.29,-size*.54,size*.19,-size*.51]);
          polygon(g,'#f1ba78',[size*.14,-size*.62,size*.27,-size*.7,size*.23,-size*.59]);g.restore();
        }
      }
    }
    if(e.flash>0 && !reduced)hitSpark(g,e,size);
    if(e.stunTime>0 && cast?.member==='gosegu' && Math.hypot(e.x-cast.x,e.y-cast.y)<=408) {
      cloud(g,0,-size*.81,7);
      star(g,11,-size*.83-3,3,'#fff1b2');
    } else if(e.stunTime>0) {
      for(let i=0;i<3;i++){const a=time*3+i*TAU/3;star(g,Math.cos(a)*13,-size*.83+Math.sin(a)*3,3,'#ffec9f');}
    }
    if(e.elite || e.treasure)championCrest(g,e,size,s.stageElapsed);
    else if(!isBoss && e.hp<e.maxHp)hpBar(g,0,-size*.82-3,size*.56,e.hp,e.maxHp,color);
    if(s.slowTime>0) {
      g.strokeStyle='#ffdc99';g.lineWidth=1.3;g.beginPath();g.ellipse(0,2,e.radius*.94,e.radius*.42,0,0,TAU);g.stroke();
      stroke(g,'#ffe6ac',1.3,[-3,-1,0,2,e.radius*.55,2]);
    }
    if(isBoss) {
      hpBar(g,0,-size*1.05,Math.max(68,size*.68),e.hp,e.maxHp,color);
      if(e.exposed>0) {
        roundBox(g,-31,-size*1.05-25,62,21,6,'#152037ef');
        text(g,'약점 노출',0,-size*1.05-14,14,'#ffdf73','center',400,displayFont);
      } else if(e.phase>0) {
        for(let i=0;i<6;i++){
          const a=i*TAU/6-time*.75,r=e.radius+5;
          litArc(g,0,0,r,a+.12,a+.84,'#ff7b89','#552647',2.3);
          star(g,Math.cos(a)*r,Math.sin(a)*r,5,'#fff0b5');
        }
      }
    }
    g.restore();
  }
  // Keep presentation state separate from the deterministic simulation. A new run
  // owns its own stride, and a stage entrance never counts as travelled distance.
  const courierPoses = new WeakMap();
  function courierPose(s,opt) {
    let pose=courierPoses.get(s);
    const now=s.stageElapsed;
    if(!pose || pose.stage!==s.stage || now<pose.time) {
      pose={stage:s.stage,time:now,x:s.x,y:s.y,left:s.dir.x<0,frame:1,travel:0,moving:false,
        dash:false,echoes:[],lastEchoX:s.x,lastEchoY:s.y};
      courierPoses.set(s,pose);
      return pose;
    }
    if(opt.paused || now===pose.time)return pose;
    const dx=s.x-pose.x, dy=s.y-pose.y, distance=Math.hypot(dx,dy);
    const moving=distance>.01;
    pose.moving=moving;
    if(Math.abs(dx)>.01)pose.left=dx<0;
    pose.dash=moving && s.dashTime>0;
    if(moving) {
      pose.travel=(pose.travel+distance)%80;
      pose.frame=Math.floor(pose.travel/20);
      // Contact and passing poses alternate while walking. A dash emphasizes
      // the two extended strides as the courier moves across the ground.
      if(pose.dash)pose.frame=pose.travel<40 ? 0 : 2;
    } else {
      pose.travel=0;
      pose.frame=1;
    }
    pose.echoes=pose.echoes.filter(mark=>now-mark.time<.17 && !opt.reducedMotion);
    if(pose.dash && !opt.reducedMotion && Math.hypot(s.x-pose.lastEchoX,s.y-pose.lastEchoY)>19) {
      pose.echoes.push({x:s.x,y:s.y,left:pose.left,frame:pose.frame,time:now,dash:true,moving:true});
      pose.lastEchoX=s.x;pose.lastEchoY=s.y;
    }
    if(!pose.dash){pose.lastEchoX=s.x;pose.lastEchoY=s.y;}
    pose.time=now;pose.x=s.x;pose.y=s.y;
    return pose;
  }

  function courierSprite(g,art,row,pose,x,y) {
    if(!pose.moving && art.standing) {
      sprite(g,art.standing,row,x,y-34,79,79,pose.left);
      return;
    }
    if(!art.walk) {
      sprite(g,art.characters,row,x,y-27,82,82,pose.left);
      return;
    }
    // All 24 cells share a ground baseline. Lean from the feet without lifting
    // them, so the character lands on the same pixel regardless of her stride.
    g.save();g.translate(x,y);
    if(pose.left)g.scale(-1,1);
    if(pose.dash)g.transform(1,0,-.095,.97,0,0);
    sprite(g,art.walk,row*4+pose.frame,0,-34,79,79,false,4,6);
    g.restore();
  }

  function drawDashTrail(g,s,art,pose) {
    const row=portraits.indexOf(s.member);
    g.save();
    for(const mark of pose.echoes) {
      g.globalAlpha=.25*clamp(1-(s.stageElapsed-mark.time)/.17,0,1);
      courierSprite(g,art,row,mark,mark.x,mark.y);
    }
    g.restore();
  }

  function drawPlayer(g,s,art,opt,pose,cast,time) {
    oval(g,s.x,s.y+3,17,5,'#091b3270');
    if(s.shieldTime>0 && cast?.member!=='ine' && cast?.member!=='viichan' && cast?.member!=='lilpa') {
      g.strokeStyle='#a3edff';g.lineWidth=1.8;
      g.beginPath();g.ellipse(s.x,s.y-26,34,39,0,0,TAU);
      g.fillStyle='#92d4ff18';g.fill();g.stroke();
    }
    g.save();
    if(s.invulnerableTime>0 && !opt.reducedMotion)g.globalAlpha=.74+Math.abs(Math.sin(time*10))*.26;
    courierSprite(g,art,portraits.indexOf(s.member),pose,s.x,s.y);g.restore();
    if(s.cargo) {
      roundBox(g,s.x+14,s.y-53,20,15,6,'#23493dec');text(g,String(s.cargo),s.x+24,s.y-45,10,'#bcffe1');
    }
  }

  function drawOccludedCourier(g,s,art,pose) {
    const boss=s.boss;
    // Vortex and knockback can bunch up a crowd on the player. Keep the
    // courier's silhouette and exact ground contact point visible through it.
    const crowded=s.enemies.some(e=>e.spawnTime<=0 && Math.abs(s.x-e.x)<e.radius+24 &&
      e.y>s.y-28 && e.y<s.y+e.radius*2+12);
    const behindBoss=boss && boss.y>s.y && Math.abs(s.x-boss.x)<boss.radius*2+12 &&
      boss.y-s.y<boss.radius*3.6;
    if(!crowded && !behindBoss)return;
    g.save();
    g.globalAlpha=.94;g.shadowColor='#bcffeb';g.shadowBlur=4;
    courierSprite(g,art,portraits.indexOf(s.member),pose,s.x,s.y);
    g.restore();
    g.save();g.beginPath();g.arc(s.x,s.y,12,0,TAU);
    g.lineWidth=3.8;g.strokeStyle='#153947';g.stroke();
    g.lineWidth=1.65;g.strokeStyle='#c1ffe5';g.stroke();
    const x=s.x,y=s.y-74;
    polygon(g,'#183342',[x-8,y-5,x+8,y-5,x,y+6]);
    polygon(g,'#c1ffe5',[x-5,y-3,x+5,y-3,x,y+3]);g.restore();
  }

  function curve(g,color,width,draw) {
    g.beginPath();draw();g.strokeStyle=color;g.lineWidth=width;g.stroke();
  }
  function arc(g,x,y,r,from,to,color,width) {
    curve(g,color,width,()=>g.arc(x,y,r,from,to));
  }
  function litArc(g,x,y,r,from,to,color,outline,width) {
    arc(g,x,y,r,from,to,outline,width+2.8);
    arc(g,x,y,r,from,to,color,width);
  }
  function crystal(g,x,y,size) {
    polygon(g,'#58436f',[x,y-size*1.4,x+size*.72,y,x,y+size*1.4,x-size*.72,y]);
    polygon(g,'#ac99ed',[x,y-size,x+size*.51,y,x,y+size,x-size*.51,y]);
    polygon(g,'#fff4ff',[x,y-size,x,y+size*.35,x-size*.5,y]);
  }
  function heart(g,x,y,size,color='#fb94bf',edge='#733852') {
    g.save();g.translate(x,y);g.scale(size,size);g.beginPath();g.moveTo(0,1);
    g.bezierCurveTo(-1.9,-.18,-.8,-1.45,0,-.56);
    g.bezierCurveTo(.82,-1.47,1.9,-.18,0,1);
    g.fillStyle=color;g.fill();g.strokeStyle=edge;g.lineWidth=.21;g.stroke();
    oval(g,-.44,-.48,.19,.1,'#fff0e4');g.restore();
  }
  function leaf(g,x,y,r,angle) {
    g.save();g.translate(x,y);g.rotate(angle);g.scale(r,r);g.beginPath();
    g.moveTo(-1,0);g.quadraticCurveTo(-.25,-1.12,1,-.22);
    g.quadraticCurveTo(.7,.78,-1,0);g.closePath();g.fillStyle='#a6d997';g.fill();
    g.strokeStyle='#496e62';g.lineWidth=.16;g.stroke();
    stroke(g,'#f8f4b6',.15,[-.72,.02,.62,-.15]);g.restore();
  }
  function pocketWatch(g,x,y,r,turn) {
    g.save();g.translate(x,y);
    roundBox(g,-r*.18,-r*1.3,r*.36,r*.45,r*.1,'#f6ca78');
    oval(g,0,0,r,r,'#705267');oval(g,0,0,r*.89,r*.89,'#f7c777');
    oval(g,0,0,r*.73,r*.73,'#fff2c4');
    for(let i=0;i<8;i++){
      const a=i*TAU/8;
      stroke(g,'#b57f62',Math.max(.8,r*.08),[Math.cos(a)*r*.59,Math.sin(a)*r*.59,Math.cos(a)*r*.68,Math.sin(a)*r*.68]);
    }
    stroke(g,'#754b59',Math.max(1.1,r*.13),[Math.cos(turn)*r*.54,Math.sin(turn)*r*.54,0,0,-r*.24,-r*.3]);
    oval(g,0,0,r*.09,r*.09,'#7c4f60');g.restore();
  }
  function cloud(g,x,y,r) {
    g.save();g.translate(x,y);g.scale(r,r);g.beginPath();g.moveTo(-1,.26);
    g.bezierCurveTo(-1.4,-.16,-1.01,-.64,-.65,-.53);
    g.bezierCurveTo(-.51,-1.12,.33,-1.16,.48,-.54);
    g.bezierCurveTo(1.24,-.76,1.55,.13,.9,.36);
    g.bezierCurveTo(.33,.6,-.64,.64,-1,.26);g.fillStyle='#d6f8ff';g.fill();
    g.strokeStyle='#6399bc';g.lineWidth=.13;g.stroke();
    curve(g,'#ffffff',.11,()=>{g.moveTo(-.56,-.54);g.quadraticCurveTo(-.22,-1.02,.17,-.74);});g.restore();
  }

  function starlightShield(g,s,cast,age,t,reduced) {
    const pulse=clamp(age/.68,0,1);
    if(age<.68) {
      const radius=reduced?125:24+(210-24)*(1-(1-pulse)**2);
      g.save();g.globalAlpha=Math.min(1,(1-pulse)*1.65);
      for(let i=0;i<8;i++){
        const a=i*TAU/8;
        litArc(g,cast.x,cast.y,radius,a+.07,a+.47,'#dfc9ff','#655381',2.9);
        crystal(g,cast.x+Math.cos(a)*radius,cast.y+Math.sin(a)*radius,6.5);
      }
      g.restore();
    }
    const x=s.x,y=s.y-33;
    // A cut-glass shield, open at its centre so the courier remains visible.
    const poly=[x,y-44,x+24,y-30,x+38,y-8,x+31,y+22,x,y+41,x-31,y+22,x-38,y-8,x-24,y-30];
    const glass=g.createLinearGradient(x-38,y-33,x+38,y+34);
    glass.addColorStop(0,'#e1c4ff54');glass.addColorStop(.49,'#c9e7ff10');glass.addColorStop(1,'#99deff4a');
    polygon(g,glass,poly);stroke(g,'#584572',4.7,[...poly,poly[0],poly[1]]);
    stroke(g,'#dfdcff',2.5,[...poly,poly[0],poly[1]]);
    stroke(g,'#c9e5ffb0',1.3,[x-31,y+22,x-26,y-6,x-24,y-30,x,y-44,x+24,y-30,x+27,y-7,x+31,y+22]);
    star(g,x,y-44,5.8,'#fff6d2');
    for(let i=0;i<3;i++){
      const a=t*.75+i*TAU/3;
      crystal(g,x+Math.cos(a)*37,y+Math.sin(a)*36,4.8);
    }
  }

  function slowClock(g,s,cast,age,t,reduced) {
    const pulse=clamp(age/.85,0,1),x=s.x,y=s.y+1;
    if(age<.85) {
      g.save();g.globalAlpha=(1-pulse)*.8;
      const r=reduced?67:33+101*pulse;
      for(let i=0;i<12;i++) {
        const a=i*TAU/12;
        stroke(g,'#ffe6a5',i%3?2:4,[cast.x+Math.cos(a)*(r-6),cast.y+Math.sin(a)*(r-6),cast.x+Math.cos(a)*r,cast.y+Math.sin(a)*r]);
      }
      arc(g,cast.x,cast.y,r-7,-Math.PI*.95,Math.PI*.65,'#ffcd79',2.4);g.restore();
    }
    // The rotating face is projected on the floor. Slowed enemies carry the same gold dial.
    g.save();g.translate(x,y);g.scale(1,.48);
    oval(g,0,0,48,48,'#77543935');
    arc(g,0,0,47,0,TAU,'#7c5661',4);arc(g,0,0,47,0,TAU,'#ffe09b',2);
    for(let i=0;i<12;i++){
      const a=i*TAU/12;
      stroke(g,i%3?'#ffd68c':'#fff4ba',i%3?1.8:3,[Math.cos(a)*39,Math.sin(a)*39,Math.cos(a)*45,Math.sin(a)*45]);
    }
    const a=-Math.PI/2+t*.85;stroke(g,'#ffe1a3',2.3,[Math.cos(a)*32,Math.sin(a)*32,0,0,8,-18]);
    g.restore();pocketWatch(g,x-31,y-56,13,-Math.PI/2+t*.8);
  }

  function nightFlight(g,s,cast,age,t,reduced) {
    const beat=reduced?0:Math.sin(t*7)*3;
    g.save();g.translate(s.x,s.y-33);
    for(const side of [-1,1]) {
      g.save();g.scale(side*1.12,1.08);g.beginPath();g.moveTo(9,9);
      g.bezierCurveTo(19,-4,41,-9,53,-27+beat);
      g.quadraticCurveTo(64,-10+beat,52,3);g.quadraticCurveTo(49,-5,41,1);
      g.quadraticCurveTo(44,9,35,15);g.quadraticCurveTo(30,10,22,18);
      g.lineTo(9,9);g.fillStyle='#635aad';g.fill();g.lineWidth=4.4;g.strokeStyle='#403960';g.stroke();
      g.lineWidth=2.1;g.strokeStyle='#bedaff';g.stroke();
      curve(g,'#e0dfff',1.8,()=>{g.moveTo(12,10);g.quadraticCurveTo(37,-4,53,-23+beat);});
      if(s.shieldTime>0)star(g,53,-23+beat,5,'#fff1b1');
      g.restore();
    }
    g.restore();
    const dx=s.dir.x,dy=s.dir.y;
    for(let i=0;i<3;i++) {
      const phase=(t*.7+i/3)%1, trail=reduced?31+i*12:24+phase*48;
      star(g,s.x-dx*trail-dy*(i-1)*11,s.y-24-dy*trail+dx*(i-1)*11,4-phase*2,'#cfdaff');
    }
    if(age<.63) {
      const p=age/.63,distance=reduced?45:24+65*p;
      g.save();g.globalAlpha=Math.min(1,(1-p)*1.6);
      for(const side of [-1,1]) {
        const swoosh=()=>{
          g.moveTo(cast.x+side*13,cast.y+4);
          g.quadraticCurveTo(cast.x+side*(distance+12),cast.y-18,cast.x+side*distance,cast.y-62);
        };
        curve(g,'#484575',6,swoosh);curve(g,'#bedeff',3,swoosh);
      }
      g.restore();
    }
  }

  function heartMagnet(g,s,cast,age,t,reduced) {
    const reach=44+s.magnetBonus+105;
    if(age<.8) {
      const p=age/.8,r=reduced?reach*.8:16+(reach-16)*(1-p);
      g.save();g.globalAlpha=Math.min(1,(1-p)*1.65);
      for(let i=0;i<5;i++) {
        const a=i*TAU/5+(reduced?0:p*.65);
        const hx=cast.x+Math.cos(a)*r,hy=cast.y+Math.sin(a)*r;
        const trail=()=>{
          g.moveTo(cast.x+Math.cos(a-.44)*(r+12),cast.y+Math.sin(a-.44)*(r+12));
          g.quadraticCurveTo(cast.x+Math.cos(a-.17)*(r+22),cast.y+Math.sin(a-.17)*(r+22),hx,hy);
        };
        curve(g,'#913e68',5.1,trail);curve(g,'#ffb5db',2.8,trail);
        heart(g,hx,hy,8+p*2);
      }
      g.restore();
    }
    if(s.cargo<s.required)for(const mail of s.stars) {
      if(mail.availableAt>s.elapsed || Math.hypot(mail.x-s.x,mail.y-s.y)>reach)continue;
      const midX=(mail.x+s.x)/2,midY=(mail.y+s.y)/2-22;
      curve(g,'#ffb4d7a8',1.8,()=>{g.moveTo(mail.x,mail.y-5);g.quadraticCurveTo(midX,midY,s.x,s.y-5);});
    }
    for(let i=0;i<3;i++) {
      const a=t*1.25+i*TAU/3;
      heart(g,s.x+Math.cos(a)*41,s.y-26+Math.sin(a)*23,8);
    }
  }

  function cloudBurst(g,s,cast,age,t,reduced) {
    const p=clamp(age/.88,0,1);
    if(age<.88) {
      const r=reduced?125:26+254*(1-(1-p)**2);
      g.save();g.globalAlpha=Math.min(1,(1-p)*1.5);
      for(let i=0;i<7;i++) {
        const a=i*TAU/7;
        litArc(g,cast.x,cast.y,r,a+.08,a+.54,'#b5f4ff','#55839d',3.3);
        cloud(g,cast.x+Math.cos(a)*r,cast.y+Math.sin(a)*r,14+4*p);
      }
      g.restore();
    }
    // Wisps linger where the knockback landed. Stunned targets show a matching cloud.
    g.save();g.globalAlpha=clamp((3.2-age)/.7,0,1)*.9;
    for(let i=0;i<3;i++){
      const a=i*TAU/3-.8;
      cloud(g,cast.x+Math.cos(a)*(39+i*4),cast.y-23+Math.sin(a)*17+Math.sin(t*2+i)*2,7+i);
    }
    g.restore();
  }

  function forestCheer(g,s,cast,age,t,reduced) {
    if(age<1.15) {
      const p=age/1.15,h=reduced?82:76+p*19;
      g.save();g.globalAlpha=clamp((1-p)*2,0,1);
      const x=s.x,y=s.y-h;
      for(let i=0;i<6;i++){
        const a=i*TAU/6, r=24+(reduced?10:p*24);
        leaf(g,cast.x+Math.cos(a)*r,cast.y-17+Math.sin(a)*r*.5,8,a);
      }
      // Distinguish a restored heart from the ward granted at full health.
      // Keep both badges above the sprite, including while the courier walks.
      if(cast.restoredHealth>0) {
        heart(g,x,y,15,'#60c192','#335c51');
        stroke(g,'#fffce0',3.4,[x-5,y,x+5,y]);stroke(g,'#fffce0',3.4,[x,y-5,x,y+5]);
      } else {
        const crest=[x-14,y-8,x,y-13,x+14,y-8,x+11,y+5,x,y+14,x-11,y+5];
        polygon(g,'#639e82',crest);stroke(g,'#385a54',3,[...crest,crest[0],crest[1]]);
        stroke(g,'#ebefbb',1.5,[...crest,crest[0],crest[1]]);
        leaf(g,x,y,8,-1);
      }
      g.restore();
    }
    const protectedNow=cast.restoredHealth===0 && s.shieldTime>0;
    for(const side of [-1,1]){
      g.save();g.translate(s.x,s.y+2);g.scale(side,1);
      const high=protectedNow?67:37, sway=reduced?0:Math.sin(t*2)*2;
      curve(g,'#698e73',3,()=>{g.moveTo(8,0);g.bezierCurveTo(32,-5,45+sway,-high*.48,28+sway,-high);});
      for(let i=0;i<4;i++){
        const f=(i+.5)/4,xx=15+Math.sin(f*Math.PI*.83)*20+sway*f;
        leaf(g,xx+(i%2?5:-3),-high*f,6.5,i%2?-.72:-2.45);
      }
      star(g,28+sway,-high,4.2,'#fff4b6');g.restore();
    }
  }

  const skillArt = {
    ine:{duration:4,draw:starlightShield}, jing:{duration:5,draw:slowClock},
    lilpa:{duration:4,draw:nightFlight}, jururu:{duration:4,draw:heartMagnet},
    gosegu:{duration:3.2,draw:cloudBurst}, viichan:{duration:3,draw:forestCheer}
  };
  function drawSkill(g,s,opt) {
    const cast=opt.skillCast;
    if(!cast || cast.member!==s.member || !skillArt[cast.member])return null;
    const age=s.stageElapsed-cast.startedAt, skill=skillArt[cast.member];
    const duration=cast.member==='viichan' && cast.restoredHealth>0 ? 2 : skill.duration;
    if(age<0 || age>=duration)return null;
    g.save();g.lineCap='round';g.lineJoin='round';
    g.globalAlpha=clamp((duration-age)/.22,0,1);
    skill.draw(g,s,cast,age,opt.reducedMotion?0:age,!!opt.reducedMotion);
    g.restore();return cast;
  }

  // The simulation owns every hit shape, endpoint and lifetime. Decorative
  // motion may stop, but the position and reach of attacks stay accurate.
  function stamp(g,r,color,angle) {
    g.rotate(angle);
    g.scale(r/20,r/20);
    polygon(g,color+'77',[-9,-9,-37,-4,-14,0,-44,4,-10,8]);
    stroke(g,'#fff9dd',1.6,[-30,-2,-11,-2]);
    roundBox(g,-13,-15,26,30,3,'#453655');
    roundBox(g,-11,-13,22,26,2,'#fff6d9');
    g.lineWidth=3;g.setLineDash([2.5,3]);g.strokeStyle='#fff6d9';g.stroke();g.setLineDash([]);
    roundBox(g,-9,-11,18,22,2,color);
    star(g,0,0,10,'#584475',5);star(g,0,0,7,'#ffe184',5);
    star(g,7,-10,5,'#fffdef');
  }
  function owl(g,time) {
    const flap=6*Math.sin(time*7);
    for(const side of [-1,1]) {
      g.save();g.scale(side,1);
      polygon(g,'#513752',[4,-4,23,-13+flap,20,-1,12,7,4,7]);
      polygon(g,'#f1bf80',[7,-2,21,-10+flap,18,-1,11,6,7,5]);
      g.restore();
    }
    polygon(g,'#513752',[-12,-15,0,-10,12,-15,10,8,0,13,-10,8]);
    polygon(g,'#ffdf9e',[-10,-12,0,-7,10,-12,8,7,0,11,-8,7]);
    for(const x of [-5,5]) {
      oval(g,x,-2,6,6,'#fffce6');oval(g,x,-2,3,3,'#483455');oval(g,x-1,-3,1,1,'#fff');
    }
    polygon(g,'#ca653b',[-2,2,2,2,0,6]);
    star(g,0,-9,4,'#fffce4');
  }
  function weaponLine(g,f,time) {
    const dx=f.x2-f.x,dy=f.y2-f.y;
    const length=Math.hypot(dx,dy);
    if(!length)return;
    g.rotate(Math.atan2(dy,dx));
    const color=f.color;
    if(f.kind==='ink') {
      // Round joins on successive segments make the trail continuous at a turn.
      const r=f.radius;
      const segment=[0,0,length,0];
      stroke(g,'#21286588',r*2,segment);
      stroke(g,color+'ba',r,segment);
      stroke(g,'#e7efff',2,segment);
      star(g,0,Math.sin(f.x*.23+f.y*.12)*r*.64,4,'#fbf2ff');
    } else if(f.kind==='beam') {
      const line=[0,0,length,0];
      stroke(g,color+'55',f.radius*2+7,line);
      stroke(g,color,Math.max(3,f.radius*1.6),line);
      stroke(g,'#fffceb',2.4,line);
      star(g,length,0,10,'#fffada');
    } else {
      const y=Math.min(9,length*.1)*Math.sin(time*11+f.x);
      const arcPoints=[0,0,length*.35,y,length*.51,-y,length*.73,y*.5,length,0];
      stroke(g,color+'80',7,arcPoints);stroke(g,color,3.2,arcPoints);
      stroke(g,'#fffceb',1.1,arcPoints);
      if(f.id==='snow')crystal(g,length*.5,-y,6);
      else if(f.id==='viichan')leaf(g,length*.5,-y,7,-.45);
      else if(f.id==='jururu')heart(g,length*.5,-y,5);
      else star(g,length*.5,-y,6,'#fffbe1');
    }
  }
  function drawWeapon(g,f,time,reduced) {
    const r=f.radius,color=f.color,angle=f.angle||0;
    const fade=clamp(f.life/f.duration,0,1);
    g.save();g.translate(f.x,f.y);
    g.globalAlpha=Math.min(1,fade*2);
    g.lineJoin='round';g.lineCap='round';
    switch(f.kind) {
      case 'ink':
      case 'beam':
      case 'link':
        weaponLine(g,f,time);
        break;
      case 'stamp':
        stamp(g,r,color,angle);
        break;
      case 'ring':
        if(f.id==='ine') {
          arc(g,0,0,r,0,TAU,color+'99',1.6);
          for(let i=0;i<4;i++) {
            const a=time*.55+i*TAU/4;
            star(g,Math.cos(a)*r,Math.sin(a)*r,4,'#fff0b9');
          }
        } else {
          arc(g,0,0,r,0,TAU,color+'6d',10);
          arc(g,0,0,r,0,TAU,'#fffde8',2.4);
          arc(g,0,0,r*.85,0,TAU,color,1.6);
        }
        break;
      case 'heart':
        g.rotate(angle);
        polygon(g,'#f091cdb8',[-8,-7,-36,0,-8,7]);
        roundBox(g,-13,-9,26,18,2,'#fff3de');g.strokeStyle='#683256';g.lineWidth=2;g.stroke();
        stroke(g,'#b05882',1.5,[-12,-7,0,1,12,-7]);
        heart(g,0,1,6.4);
        break;
      case 'clock':
        pocketWatch(g,r*.65,-r*.55,11,-Math.PI/2+angle);
        arc(g,r*.65,-r*.55,13,-Math.PI/2,-Math.PI/2+angle,'#ffe281',2);
        break;
      case 'cloud':
        g.rotate(angle);cloud(g,-r*.95,0,r*.52);cloud(g,0,0,r);
        stroke(g,'#4881a9',2,[-3,-6,2,-3,-3,0]);
        star(g,r,0,7,'#fff7c8');
        break;
      case 'bloom':
        oval(g,0,0,r,r,color+'2a');
        arc(g,0,0,r,0,TAU,'#c4ffb0',2);
        for(let i=0;i<6;i++) {
          const a=time*.38+i*TAU/6;
          leaf(g,Math.cos(a)*r,Math.sin(a)*r,9,a+1.12);
        }
        for(let i=0;i<5;i++) {
          g.rotate(TAU/5);oval(g,0,-8,5,8,'#fff9d4');
        }
        oval(g,0,0,6,6,'#ffc254');
        break;
      case 'burst': {
        const extent=reduced?r:r*(1-.55*fade*fade);
        arc(g,0,0,extent,0,TAU,color+'73',6);
        arc(g,0,0,extent,0,TAU,'#fff9dccc',1.7);
        if(!reduced) {
          for(let i=0;i<7;i++) {
            g.rotate(TAU/7);
            polygon(g,color,[extent*.45,-1,extent*.95,0,extent*.45,3,extent*.2,0]);
          }
          star(g,0,0,Math.min(22,extent),'#fff7d9');
        }
        break;
      }
      case 'trap':
        g.setLineDash([3,5]);arc(g,0,0,r,0,TAU,color,2);g.setLineDash([]);
        oval(g,0,0,13,13,'#512e52');oval(g,0,0,11,11,color);
        star(g,0,0,8,'#fff3c1',6);
        break;
      case 'star':
        if(f.id==='owl'){owl(g,time);break;}
        if(f.id==='snow') {
          for(let i=0;i<6;i++) {
            g.rotate(TAU/6);
            stroke(g,'#5695cb',4,[0,0,0,r]);stroke(g,'#eaffff',2,[0,0,0,r]);
            stroke(g,color,2,[-5,r*.8,0,r*.59,5,r*.8]);
          }
          break;
        }
        g.rotate(angle);
        polygon(g,color+'ac',[-r*.4,-6,-r*3.2,0,-r*.4,6]);
        star(g,0,0,r+1.5,'#3a3459',5);star(g,0,0,r,color,5);
        star(g,1,0,r*.64,'#fffbe4',5);
        break;
      case 'wind':
        oval(g,0,0,r,r,color+'24');
        g.rotate(time*3);
        for(let i=0;i<3;i++) {
          g.rotate(TAU/3);
          g.beginPath();g.moveTo(r,0);
          g.bezierCurveTo(r,-r*.4,r*.4,-r*.9,0,-r*.6);
          g.quadraticCurveTo(r*.54,-r*.76,r,0);
          g.fillStyle=color;g.fill();
          arc(g,0,0,r*.47,.2,1.89,'#f5eeff',2);
        }
        star(g,0,0,10,'#fff9e8');
        break;
      case 'leaf':
        leaf(g,0,0,r,angle);
        break;
    }
    g.restore();
  }

  function drawCharge(g,s,time) {
    const active=s.surgeTime>0,full=s.charge>=10;
    const level=active?Math.min(1,s.surgeTime/(s.surgeDuration||3)):s.charge/10;
    const tint=active?'#fff5b0':full?'#ffdd72':'#87ffe1';
    g.save();g.translate(s.x,s.y);
    if(active) {
      glow(g,0,-29,63,'#ffd96c6a');
      for(let i=0;i<6;i++) {
        const a=i*TAU/6+time*1.8;
        star(g,Math.cos(a)*41,-28+Math.sin(a)*43,5,'#fff7bd');
      }
    }
    // A low arc just below the courier leaves the contact point unobstructed.
    g.scale(1,.56);
    const start=.23*Math.PI,end=.77*Math.PI;
    arc(g,0,0,35,start,end,'#162846ed',10);
    if(level>0)arc(g,0,0,35,start,start+(end-start)*level,tint,5.4);
    if(active || full)for(const side of [-1,1])star(g,side*29,21,7,tint);
    g.restore();
  }
  function drawShot(g,shot) {
    const nova=shot.kind==='nova',angle=Math.atan2(shot.vy,shot.vx);
    g.save();g.translate(shot.x,shot.y-8);g.rotate(angle);
    const length=nova?30:22, color=nova?'#b3d2ff':'#ffdb81';
    const gradient=g.createLinearGradient(-length,0,3,0);
    gradient.addColorStop(0,nova?'#9caff600':'#ffc08100');gradient.addColorStop(1,color);
    polygon(g,gradient,[-length,-2,-2,-4,6,0,-2,4,-length,2]);
    polygon(g,'#fff9db',[-5,0,0,-3,6,0,0,3]);
    if(nova)stroke(g,'#c4edff',1.4,[-18,-5,-7,-6,0,-3]);
    g.restore();
  }
  function drawLetter(g,art,item,bob,marked,ready) {
    const ink={express:'#ffd184',ward:'#8ee3ff',signal:'#dda8ff'}[item.stamp];
    oval(g,item.x,item.y+7,13,4,'#1924456e');
    glow(g,item.x,item.y,ready?36:24,ready?'#ffdc72b8':(ink||'#ffcf68')+'60');
    if(ready) {
      litArc(g,item.x,item.y-3+bob,21,0,TAU,'#ffdf7e','#78485b',1.8);
      star(g,item.x-17,item.y-16+bob,6,'#fff8be');
    }
    if(marked) {
      g.beginPath();g.ellipse(item.x,item.y+6,16,5,0,0,TAU);
      g.lineWidth=1.4;g.strokeStyle='#fae5ada6';g.stroke();
    }
    sprite(g,art.items,0,item.x,item.y-3+bob,40);
    if(!ink)return;
    const x=item.x+13,y=item.y-13+bob;
    oval(g,x,y,7,7,'#2b3550');oval(g,x,y,5.8,5.8,ink);
    if(item.stamp==='ward')polygon(g,'#356480',[x-3,y-3,x+3,y-3,x+3,y,x,y+4,x-3,y]);
    else if(item.stamp==='signal')star(g,x,y,4,'#644f88');
    else {
      stroke(g,'#855826',1.6,[x-3,y-2,x-1,y,x-3,y+2]);
      stroke(g,'#855826',1.6,[x,y-2,x+2,y,x,y+2]);
    }
  }
  function drawEffects(g,opt) {
    g.save();
    for(const p of opt.particles || []) {
      g.globalAlpha=clamp(p.life*2,0,1);g.fillStyle=p.color;g.fillRect(p.x,p.y,p.size,p.size);
    }
    for(const r of opt.rings || []) {
      g.globalAlpha=clamp(r.life,0,1);g.strokeStyle=r.color;g.lineWidth=2.7;
      g.beginPath();g.arc(r.x,r.y,r.radius,0,TAU);g.stroke();
    }
    g.textAlign='center';g.textBaseline='middle';g.lineJoin='round';
    for(const f of opt.floaters || []) {
      g.font=(f.crit?'22px ':'15px ')+displayFont;
      g.globalAlpha=clamp(f.life*3,0,1);g.strokeStyle='#18233be6';g.lineWidth=f.crit?5:3;g.strokeText(f.text,f.x,f.y);
      g.fillStyle=f.color;g.fillText(f.text,f.x,f.y);
    }
    g.restore();
  }

  function goalFor(s) {
    if(s.cargo>=s.required) return s.boss ?
      {point:s.boss,label:s.boss.name,color:'#ffb9bc'} : {point:s.beacon,label:'배달함',color:'#baffe0'};
    let closest=null, shortest=Infinity;
    for(const item of s.stars) {
      if(item.availableAt>s.elapsed)continue;
      const dx=item.x-s.x,dy=item.y-s.y,d=dx*dx+dy*dy;
      if(d<shortest){shortest=d;closest=item;}
    }
    return {point:closest||s.beacon,label:closest?'편지':'배달함',color:closest?'#ffdea0':'#baffe0'};
  }
  function miniMap(g,s,cam,arena,image,canvasWidth,compact,target) {
    const width=compact?91:142, height=width*arena.height/arena.width;
    const padding=3, x=canvasWidth-width-padding*2-10, y=10;
    const sx=width/arena.width, sy=height/arena.height;
    g.save();g.translate(x,y);
    roundBox(g,0,0,width+padding*2,height+padding*2,7,'#19223cf0');
    g.strokeStyle='#f0dbb49c';g.lineWidth=1;g.stroke();
    g.translate(padding,padding);
    g.beginPath();g.roundRect(0,0,width,height,4);g.clip();
    g.drawImage(image,0,0,width,height);
    g.fillStyle='#18223c96';g.fillRect(0,0,width,height);

    const b=arena.bounds;
    g.beginPath();g.rect(0,0,width,height);
    g.rect(b.left*sx,b.top*sy,(b.right-b.left)*sx,(b.bottom-b.top)*sy);
    g.fillStyle='#181a326e';g.fill('evenodd');
    g.strokeStyle='#efd7a775';g.lineWidth=.7;
    g.strokeRect(b.left*sx,b.top*sy,(b.right-b.left)*sx,(b.bottom-b.top)*sy);
    const view=[cam.x*sx,cam.y*sy,cam.width*sx,cam.height*sy];
    g.fillStyle='#e5ffed20';g.fillRect(...view);
    g.strokeStyle='#e3ffefad';g.lineWidth=1;g.strokeRect(...view);
    if(s.cargo<s.required) {
      for(const letter of s.stars) {
        if(letter.availableAt>s.elapsed)continue;
        const px=letter.x*sx, py=letter.y*sy;
        oval(g,px,py,2,2,'#42374a');
        oval(g,px,py,1.3,1.3,'#ffdf93');
      }
      if(target.point!==s.beacon) {
        g.beginPath();g.arc(target.point.x*sx,target.point.y*sy,3.1,0,TAU);
        g.lineWidth=1;g.strokeStyle='#ffeaad';g.stroke();
      }
    }
    if(s.anchor) {
      const ax=s.anchor.x*sx,ay=s.anchor.y*sy;
      oval(g,ax,ay,3.6,3.6,'#13283f');
      star(g,ax,ay,3.5,'#8dfbff');
    }
    for(const e of s.enemies)if(e.treasure) {
      const tx=e.x*sx,ty=e.y*sy;
      oval(g,tx,ty,3.7,3.7,'#512e48');
      polygon(g,'#ffdc76',[tx,ty-3.5,tx+3,ty,tx,ty+3.5,tx-3,ty]);
    }
    // Mark the box even when a nearby letter or boss is the current objective.
    const mx=s.beacon.x*sx, my=s.beacon.y*sy;
    roundBox(g,mx-4.5,my-3.4,9,6.8,1.5,'#212e43');
    roundBox(g,mx-3.5,my-2.4,7,4.8,1,'#ffe1a2');
    stroke(g,'#72563f',.85,[mx-3,my-1.8,mx,my+.3,mx+3,my-1.8]);
    if(s.boss) {
      const bx=s.boss.x*sx, by=s.boss.y*sy;
      polygon(g,'#3c243a',[bx,by-5,bx+4.5,by,bx,by+5,bx-4.5,by]);
      polygon(g,'#ff8c99',[bx,by-3.5,bx+3,by,bx,by+3.5,bx-3,by]);
    }
    g.save();g.translate(s.x*sx,s.y*sy);g.rotate(Math.atan2(s.dir.y,s.dir.x));
    polygon(g,'#173943',[6.1,0,-4.6,-4.5,-3.3,0,-4.6,4.5]);
    polygon(g,'#baffea',[4.4,0,-3,-2.6,-2,0,-3,2.6]);g.restore();
    g.restore();
    return {x,y,w:width+padding*2,h:height+padding*2};
  }
  function direction(g,s,target,cam,scale,w,h,map,compact) {
    const goal=target.point, tx=(goal.x-cam.x)*scale,ty=(goal.y-cam.y)*scale;
    if(tx>=13 && tx<w-13 && ty>=18 && ty<h-20)return;
    const px=(s.x-cam.x)*scale,py=(s.y-cam.y)*scale,dx=tx-px,dy=ty-py;
    const margin=compact?18:24,bot=h-(compact?31:36);
    const fx=dx>0?(w-margin-px)/dx:dx<0?(margin-px)/dx:Infinity;
    const fy=dy>0?(bot-py)/dy:dy<0?(margin-py)/dy:Infinity;
    const f=Math.max(0,Math.min(fx,fy));
    const x=clamp(px+dx*f,margin,w-margin), raw=clamp(py+dy*f,margin,bot);
    const y=(x>map.x-16 && raw<map.y+map.h+17)?map.y+map.h+17:raw;
    g.save();g.translate(x,y);g.rotate(Math.atan2(dy,dx));
    oval(g,0,0,12,12,'#203049e6');polygon(g,target.color,[-5,-6,8,0,-5,6,-1,0]);g.restore();
    const label=target.label;g.font='700 11px '+bodyFont;
    const lw=g.measureText(label).width+12;
    const lx=clamp(x+(x<w*.5?19+lw/2:-19-lw/2),lw/2+3,w-lw/2-3);
    roundBox(g,lx-lw/2,y-9,lw,18,5,'#1c3046df');text(g,label,lx,y,11,target.color);
  }
  function draw(ctx,art,s,opt={}) {
    if(!s || !art.characters || !art.items)return;
    const image=s.stage===0 ? art.plaza : art['stage'+String(s.stage+1).padStart(2,'0')];
    if(!image)return;
    const arena=s.arena || E.ARENA;
    const canvas=ctx.canvas, rect=canvas.getBoundingClientRect();
    if(!rect.width || !rect.height)return;
    const w=rect.width,h=rect.height,dpr=Math.min(2,global.devicePixelRatio||1);
    const pw=Math.round(w*dpr),ph=Math.round(h*dpr);
    if(canvas.width!==pw || canvas.height!==ph){canvas.width=pw;canvas.height=ph;}
    const cam=getCamera(s,w/h,opt.compact),scale=w/cam.width;
    const t=opt.reducedMotion?0:(opt.elapsed ?? s.elapsed);
    if(opt.shake>0 && !opt.reducedMotion && !opt.paused && s.mode==='playing') {
      const kick=clamp(opt.shake,0,1)*4;
      cam.x=clamp(cam.x+kick*Math.sin(t*91),0,arena.width-cam.width);
      cam.y=clamp(cam.y+kick*Math.cos(t*77),0,arena.height-cam.height);
    }
    const pose=courierPose(s,opt);
    ctx.save();
    ctx.setTransform(pw/w*scale,0,0,ph/h*scale,-cam.x*pw/w*scale,-cam.y*ph/h*scale);
    drawField(ctx,image,arena,cam);
    const entities=[];
    if(inView(cam,s.beacon,125)) {
      drawStop(ctx,s);
      entities.push({type:'box',y:s.beacon.y});
    }
    const airborne=[];
    for(const f of s.weaponFX || []) {
      if(f.x2==null && !inView(cam,f,f.radius+50))continue;
      if(f.kind==='clock' || f.kind==='heart' || f.kind==='stamp' || f.kind==='star')airborne.push(f);
      else drawWeapon(ctx,f,t,opt.reducedMotion);
    }
    const cast=drawSkill(ctx,s,opt);
    drawDashTrail(ctx,s,art,pose);
    if(s.anchor && inView(cam,s.anchor))drawAnchor(ctx,s);
    for(const haz of s.hazards||[])drawHazard(ctx,haz,false);
    const target=goalFor(s),showLetters=s.cargo<s.required;
    if(showLetters)for(const item of s.stars) {
      if(item.availableAt>s.elapsed || !inView(cam,item,35))continue;
      const bob=opt.reducedMotion?0:Math.sin(t*3+item.phase)*2.6;
      drawLetter(ctx,art,item,bob,item===target.point,s.charge>=10);
    }
    for(const e of s.enemies)if(inView(cam,e))entities.push({type:'enemy',p:e,y:e.y});
    if(s.boss && inView(cam,s.boss,200))entities.push({type:'boss',p:s.boss,y:s.boss.y});
    entities.push({type:'player',y:s.y});
    entities.sort((a,b)=>a.y-b.y);
    for(const unit of entities){
      if(unit.type==='box')mailbox(ctx,art,s);
      else if(unit.type==='player') {
        drawCharge(ctx,s,t);
        drawPlayer(ctx,s,art,opt,pose,cast,t);
      }
      else drawEnemy(ctx,art,s,unit.p,t,unit.type==='boss',opt.reducedMotion,cast);
    }
    for(const f of airborne)drawWeapon(ctx,f,t,opt.reducedMotion);
    for(const shot of s.projectiles||[])if(inView(cam,shot,35))drawShot(ctx,shot);
    drawEffects(ctx,opt);
    drawOccludedCourier(ctx,s,art,pose);
    for(const haz of s.hazards||[])drawHazard(ctx,haz,true);
    ctx.setTransform(pw/w,0,0,ph/h,0,0);
    const map=miniMap(ctx,s,cam,arena,image,w,opt.compact,target);
    direction(ctx,s,target,cam,scale,w,h,map,opt.compact);
    if(opt.countdown>0) {
      ctx.fillStyle='#17244168';ctx.fillRect(0,0,w,h);
      const x=w/2,y=h*.46;
      text(ctx,opt.countdown>1.25?'READY':'GO!',x,y,opt.compact?48:69,'#fff0bf','center',400,displayFont);
    }
    ctx.restore();
  }

  // Draw only when opening cards or the collection. Gear and weapons share the
  // same brass edges and shaded enamel on a transparent background.
  function weaponIcon(g,id) {
    const {width:w,height:h}=g.canvas;
    g.save();g.setTransform(w/100,0,0,h/100,w/2,h/2);
    g.clearRect(-50,-50,100,100);
    g.lineCap='round';g.lineJoin='round';
    const shade='#452d41', ivory='#fff4ce';
    function glaze(top,mid,bottom) {
      const p=g.createLinearGradient(-17,-34,14,35);
      p.addColorStop(0,top);p.addColorStop(.44,mid);p.addColorStop(.79,bottom);p.addColorStop(1,mid);
      return p;
    }
    const brass=glaze('#fff7c7','#f6c56d','#bd622e');
    const lilac=glaze('#eddaff','#b28ce8','#614798');
    const blue=glaze('#dcffff','#74c8e3','#3e679d');
    const plum=glaze('#ae84ad','#644469','#36243d');
    const mint=glaze('#dbffab','#7cce92','#308278');
    const ruby=glaze('#ffcbc8','#ed7187','#a82552');
    const paper=glaze('#fffff0','#ffeec6','#dd9b73');
    const metal=glaze('#b6edcf','#669e97','#355469');
    function path(d,fill,edge=shade,size=2) {
      const p=new Path2D(d);
      if(fill){g.fillStyle=fill;g.fill(p);}
      if(edge){g.lineWidth=size;g.strokeStyle=edge;g.stroke(p);}
    }
    function rim(size=2,edge=shade){g.strokeStyle=edge;g.lineWidth=size;g.stroke();}
    function disk(x,y,r,fill,size=2){oval(g,x,y,r,r,fill);rim(size);}
    function box(x,y,w,h,r,fill){roundBox(g,x,y,w,h,r,fill);rim();}
    function jewel(x,y,r,fill=brass) {
      star(g,x,y,r,fill,5);rim(1.5);
      star(g,x-.3,y-.5,r*.63,'#ffefae',5);
    }
    function shine(x,y,r) {
      star(g,x,y,r,'#ffe299');rim(1.2,'#a76637');
      star(g,x,y,r*.64,'#fffbe2');
    }
    function mirror(fn){g.save();fn();g.scale(-1,1);fn();g.restore();}
    function wings() {
      mirror(()=>path('M14 7Q22 -13 44 -24Q45 -11 35 -5L43 -7Q43 1 33 4L38 5Q32 14 14 16Z',paper));
    }
    g.save();
    switch(id) {
      case 'ine':
        g.rotate(.24);
        box(-26,-35,52,70,4,paper);
        g.setLineDash([3,3]);g.strokeStyle=ivory;g.lineWidth=4;g.stroke();g.setLineDash([]);
        box(-21,-29,42,58,2,lilac);
        disk(0,-2,17,plum,1.5);jewel(0,-2,14);
        path('M-30 2C-64 32 4 30 34 -5Q44 -16 27 -16Q52 -17 38 -2C7 36 -66 35 -30 2Z',brass,shade,1.2);
        shine(-14,-23,5);shine(24,12,7);
        break;
      case 'jing':
        g.rotate(.26);g.translate(0,4);
        disk(0,-36,10,brass);disk(0,-36,5,plum);
        box(-8,-37,16,8,2,brass);disk(0,0,35,brass);disk(0,0,29,plum);
        disk(0,0,26,paper,1.5);
        for(let i=0;i<12;i++){
          stroke(g,'#9c5b50',i%3?1.4:3,[0,-23,0,i%3?-20:-18]);g.rotate(TAU/12);
        }
        stroke(g,shade,3,[-13,-5,0,0,8,-17]);disk(0,0,4,ruby,1.5);
        jewel(23,21,12);
        break;
      case 'lilpa':
        path('M-37 26Q-23 10 -4 -9Q16 -26 40 -34Q38 -19 24 -9L29 -11Q26 0 11 4L19 2Q9 14 -9 11L-2 15Q-17 21 -23 17L-36 32Z',blue);
        path('M-33 23Q-7 -5 35 -29Q8 -2 -8 6L-18 6Z',lilac,shade,1.3);
        path('M-41 10L-12 -20M-22 32L0 21M-7 33L15 18',null,'#517ab8',3);
        jewel(-13,9,15);shine(-33,24,7);
        break;
      case 'jururu':
        wings();g.rotate(-.18);
        box(-33,-20,66,45,5,ruby);
        path('M-32 21L0 -3L32 21Q32 25 28 25H-28Q-32 25 -32 21Z',paper);
        path('M-32 -16L-2 9Q0 11 2 9L32 -16Q32 -20 28 -20H-28Q-32 -20 -32 -16Z',paper);
        disk(0,6,14,brass);
        heart(g,0,6,10,ruby);shine(18,-12,6);
        break;
      case 'gosegu':
        g.rotate(-.42);
        path('M-30 -9Q-40 4 -31 15L19 17V-13Z',metal);
        box(-22,-13,8,31,2,brass);box(7,-16,10,36,3,brass);
        oval(g,17,2,7,17,plum);rim();
        disk(-14,16,15,brass);disk(-14,16,10,plum);jewel(-14,16,8);
        cloud(g,33,-2,11);cloud(g,25,-16,15);shine(6,-25,7);
        break;
      case 'viichan':
        path('M0 37Q-27 36 -38 15Q-20 7 0 22Q18 8 38 14Q34 35 0 37Z',mint);
        path('M-28 20L0 31L29 18',null,'#d5fbb3',2);
        g.translate(0,-6);
        for(let i=0;i<6;i++){
          oval(g,0,-19,13,16,paper);rim(1.7);g.rotate(TAU/6);
        }
        disk(0,0,17,brass);disk(0,0,13,mint,1.4);jewel(0,0,10);
        break;
      case 'meteor':
        path('M-32 -3Q-22 -19 -6 -21L-12 -15L39 -37L20 -10L28 -13L-3 25Z',ruby);
        path('M-18 -5L26 -26L6 0L-6 12Z',brass,shade,1.2);
        disk(-11,11,25,plum);jewel(-11,11,22);
        shine(-9,-9,7);shine(25,-26,6);
        break;
      case 'bell':
        g.rotate(.32);
        disk(0,-32,9,brass);disk(0,-32,4,plum,1.2);
        disk(0,26,11,ruby);
        path('M-31 20C-15 9 -29 -26 0 -26C29 -26 15 9 31 20Z',brass);
        box(-34,16,68,11,5,brass);
        path('M-14 7Q-13 -16 -6 -17',null,'#fff4bb',3);
        jewel(3,0,11,ruby);
        break;
      case 'rail':
        wings();
        path('M-17 21L-28 37M17 21L28 37M-22 32H22',null,shade,5);
        box(-24,-34,48,61,10,metal);
        box(-19,-28,38,9,4,brass);box(-18,-14,36,20,3,blue);
        stroke(g,shade,2,[0,-14,0,6]);
        mirror(()=>disk(-14,16,5,paper));
        jewel(0,15,9);
        break;
      case 'snow':
        for(let i=0;i<6;i++) {
          path('M-4 -7L-4 -19L-12 -24L-10 -29L-4 -26L0 -40L4 -26L10 -29L12 -24L4 -19L4 -7Z',blue,shade,1.6);
          g.rotate(TAU/6);
        }
        disk(0,0,13,ivory);jewel(0,0,10);
        break;
      case 'mine':
        g.rotate(-.18);
        mirror(()=>path('M0 -19C-4 -47 -36 -32 -19 -20Z',ruby));
        box(-27,-11,54,43,5,paper);box(-31,-20,62,16,4,brass);
        box(-6,-21,12,53,1,ruby);disk(0,-2,14,plum);jewel(0,-2,11);
        break;
      case 'vortex':
        for(let i=0;i<3;i++) {
          path('M-3 0C-34 -12 -10 -43 20 -34C-1 -32 -8 -15 5 -10Z',mint);
          path('M-7 -6Q-23 -22 5 -32',null,ivory,2);
          g.rotate(TAU/3);
        }
        disk(0,0,14,plum);jewel(0,0,11);
        break;
      case 'prism':
        g.rotate(.62);
        path('M0 -42L20 -20L11 15L0 39L-11 15L-20 -20Z',lilac);
        path('M0 -41L7 -20L0 13L-7 -20Z',paper,shade,1.4);
        path('M-19 -20H19M0 16V37',null,shade,1.8);
        box(-13,8,26,9,3,brass);disk(0,12,6,blue,1.3);
        break;
      case 'owl':
        g.translate(0,6);g.scale(1.68,1.68);owl(g,0);
        box(-8,8,16,5,1.5,ruby);jewel(0,10,4);
        break;
      case 'speed':
        g.rotate(-.23);
        path('M-38 14Q-40 2 -21 0L-8 -15Q-3 -20 6 -13L18 -15Q26 -18 29 -7L33 10Q34 16 26 17L18 18Q6 16 -6 21L-28 22Z',mint);
        path('M-38 11Q-27 18 -6 14Q9 8 18 11L33 8V15Q32 20 25 20L17 21Q6 19 -6 24Q-32 29 -38 20Z',paper);
        path('M8 -5Q20 -23 40 -28Q40 -21 33 -16L39 -17Q38 -9 28 -6L34 -5Q29 2 12 3Z',paper);
        path('M-16 -5L-6 0M-11 -11L-1 -6',null,shade,4);
        path('M-16 -5L-6 0M-11 -11L-1 -6',null,'#fa94aa',2);
        disk(11,-1,9,brass);jewel(11,-1,7);
        break;
      case 'shield':
        g.rotate(.09);
        path('M-16 -17Q-14 -41 0 -41Q16 -41 17 -17L10 -16Q8 -34 0 -34Q-8 -34 -9 -17Z',metal);
        box(-33,-21,66,51,10,metal);
        path('M-31 -15Q-27 -25 -17 -25H17Q30 -25 32 -15L31 0Q0 15 -31 0Z',mint);
        mirror(()=>box(-26,-2,9,25,3,brass));
        path('M-15 -3L0 -9L15 -3V10Q15 19 0 25Q-15 19 -15 10Z',brass);
        path('M-10 0L0 -4L10 0V9Q10 16 0 20Q-10 16 -10 9Z',plum,shade,1.2);
        jewel(0,7,9);
        break;
      case 'quill':
        path('M-17 17Q-23 -8 -2 -23Q12 -34 37 -39Q41 -24 34 -12L23 -8L30 -7Q24 4 7 9L-2 7L3 11Q-3 15 -17 17Z',lilac);
        path('M-23 21Q-6 0 29 -30Q-1 2 -19 25Z',brass,shade,1.3);
        path('M-21 12L-12 21L-22 33L-38 39L-33 22Z',brass);
        stroke(g,shade,2,[-38,39,-26,27]);disk(-26,27,2,plum,1);
        g.save();g.rotate(.78);box(-11,20,22,7,2,brass);g.restore();
        jewel(11,-15,9);
        break;
      case 'magnet':
        g.rotate(.25);g.translate(0,3);
        disk(0,-35,9,brass);disk(0,-35,4,plum,1.4);
        disk(0,0,35,metal);disk(0,0,30,brass);disk(0,0,25,paper);
        star(g,0,0,23,metal);rim(1.4);
        g.rotate(.46);
        path('M0 -28L7 0H-7Z',ruby);
        path('M-7 0H7L0 28Z',blue);
        disk(0,0,5,brass);
        break;
      case 'fan':
        mirror(()=>{
          path('M0 15Q7 -3 12 -29Q23 -16 17 -6Q29 -21 42 -26Q45 -11 34 -6L42 -8Q41 3 31 5L37 6Q27 18 9 18Z',paper);
          path('M14 8L34 -14M21 8L34 -1',null,'#c7895c',2);
        });
        box(-25,-3,50,32,4,blue);
        path('M-24 1L0 19L24 1Q24 -3 20 -3H-20Q-24 -3 -24 1Z',lilac);
        jewel(0,14,11);
        break;
      case 'spool':
        g.rotate(-.2);disk(0,0,34,brass);disk(0,0,28,plum);
        for(let i=0;i<4;i++) {
          arc(g,0,0,9+i*4,i*.65,i*.65+TAU-.4,'#d8abc2',2);
        }
        disk(0,0,7,brass);disk(0,0,3,ruby,1.3);
        g.translate(-17,-14);
        for(let i=0;i<8;i++){box(-3,-19,6,10,1,brass);g.rotate(TAU/8);}
        disk(0,0,14,brass);disk(0,0,8,metal);disk(0,0,4,paper,1.4);
        break;
      case 'ribbon':
        g.rotate(.16);
        mirror(()=>{
          path('M-8 1Q-10 18 -30 29L-19 31L-15 41Q0 30 2 3Z',ruby);
          path('M0 -6Q-33 -41 -39 -9Q-45 18 -5 5Z',ruby);
          path('M-4 2Q-34 -10 -37 1Q-29 13 -4 2Z',plum,shade,1.4);
          path('M-23 -20Q-30 -14 -31 -4M-20 24L-10 31',null,'#ffdc8a',3);
        });
        disk(0,-1,13,brass);disk(0,-1,10,ruby,1.2);jewel(0,-1,9);
        break;
      case 'focus':
        g.rotate(-.27);
        path('M-11 14Q-1 0 -11 -8C-35 -44 35 -44 11 -8Q1 0 11 14Z',ruby);
        box(-11,-2,22,8,3,brass);box(-25,10,50,15,4,brass);
        box(-29,22,58,8,2,plum);jewel(0,-19,11);
        break;
      case 'reach':
        g.rotate(.7);
        box(-6,7,12,37,4,metal);box(-8,31,16,8,2,brass);
        disk(0,-13,27,brass);disk(0,-13,22,blue);
        arc(g,0,-13,17,3.26,4.64,ivory,3);
        jewel(2,-11,13);
        break;
      case 'ink':
        g.rotate(.22);
        box(-11,-37,22,14,3,brass);
        path('M-13 -23V-12L-29 0V28Q0 39 29 28V0L13 -12V-23Z',blue);
        path('M-25 0Q-12 5 2 1T25 1V25Q0 34 -25 25Z',plum);
        box(-16,-27,32,9,3,brass);jewel(0,13,13);
        break;
      case 'repair':
        g.rotate(-.16);box(-15,-31,30,18,5,brass);box(-10,-26,20,9,2,plum);
        box(-33,-18,66,45,8,ruby);
        box(-24,-20,10,11,2,brass);box(14,-20,10,11,2,brass);
        disk(0,5,16,paper);
        stroke(g,'#c73659',6,[-8,5,8,5]);stroke(g,'#c73659',6,[0,-3,0,13]);
        break;
      case 'boost':
        wings();disk(0,0,28,metal);disk(0,0,23,plum);
        path('M5 -37L-22 7L-2 6L-10 38L23 -8L5 -7L19 -37Z',brass);
        stroke(g,ivory,2,[-14,1,8,-31]);
        break;
      case 'tip':
        for(let i=0;i<3;i++){
          const x=i*7-8,y=11-i*9;
          disk(x,y,27,brass);disk(x,y,22,ruby);jewel(x,y,19);
        }
        break;
    }
    g.restore();
    shine(34,-27,6);shine(-34,21,4.5);
    g.restore();
  }
  global.CourierRenderer=Object.freeze({draw,getCamera,weaponIcon});
})(globalThis);
