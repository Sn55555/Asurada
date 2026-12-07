// Index continuous stretches by distance so the same bend can be compared at different speeds.
const lineMonitor = (() => {
  const palette = ['#9ef0ed', '#f3ce92', '#edacc7', '#bdd2ff', '#dcf398'];
  const cache = new WeakMap();
  const length = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
  function runs(lap) {
    if (cache.has(lap)) return cache.get(lap);
    const result = trackRuns(lap.points).map(rows => {
      const points = [];
      for (const row of rows) {
        const p = {x:row[6], y:-row[7], time:row[0], speed:row[1], s:0};
        const last = points.at(-1);
        if (last) p.s = last.s + length(last,p);
        points.push(p);
      }
      return points;
    }).filter(run => run.at(-1).s > 2);
    cache.set(lap,result);
    return result;
  }

  function sample(run, s) {
    let lo = 0, hi = run.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (run[mid].s < s) lo = mid + 1;
      else hi = mid;
    }
    const b = run[lo], a = run[lo-1] || b;
    const k = Math.max(0, Math.min(1,(s-a.s)/(b.s-a.s || 1)));
    return {x:a.x+(b.x-a.x)*k, y:a.y+(b.y-a.y)*k, time:a.time+(b.time-a.time)*k, speed:a.speed+(b.speed-a.speed)*k, s};
  }

  function direction(run, p, reach) {
    const a = sample(run,p.s-reach), b = sample(run,p.s+reach);
    const span = length(a,b) || 1;
    return {x:(b.x-a.x)/span, y:(b.y-a.y)/span};
  }
  function selectBend(lap, targetTime) {
    let best = Infinity, choice;
    for (const run of runs(lap)) for (const p of run) {
      let score;
      if (Number.isFinite(targetTime)) score = Math.abs(targetTime-p.time);
      else {
        const a = sample(run,p.s-42), b = sample(run,p.s+42);
        const cos = ((p.x-a.x)*(b.x-p.x)+(p.y-a.y)*(b.y-p.y)) / (length(a,p)*length(b,p) || 1);
        score = Math.abs(cos + .35) + (Math.min(p.s,run.at(-1).s-p.s)<90 ? 5 : 0);
      }
      if (score < best) { best = score; choice = {run,p}; }
    }
    return choice;
  }
  function match(lap, p, heading) {
    let best = 23, choice;
    for (const run of runs(lap)) for (let i=1;i<run.length;i++) {
      const a=run[i-1], b=run[i], d=b.s-a.s;
      if (!d) continue;
      const x=(b.x-a.x)/d, y=(b.y-a.y)/d;
      if (x*heading.x+y*heading.y < .55) continue;
      const k=Math.max(0,Math.min(d,(p.x-a.x)*x+(p.y-a.y)*y));
      const dist=Math.hypot(p.x-a.x-k*x,p.y-a.y-k*y);
      if (dist<best) { best=dist; choice={run,p:sample(run,a.s+k)}; }
    }
    return choice;
  }
  const edgeCache = new WeakMap();

  // Cubic Bézier interpolation in world metres. Adjacent segments share a tangent
  // direction, and both original endpoints remain exact. Keep distant fixes linear.
  function smoothPolyline(points, closed = false) {
    const n = points.length;
    if (n < 3) return points;
    const at = i => points[closed ? (i+n)%n : Math.max(0,Math.min(i,n-1))];
    const unit = (x,y) => {
      const d = Math.hypot(x,y);
      return d ? {x:x/d,y:y/d} : {x:0,y:0};
    };
    const tangents = points.map((p,i) => {
      const prev = at(i-1), next = at(i+1);
      const incoming = unit(p.x-prev.x,p.y-prev.y);
      const outgoing = unit(next.x-p.x,next.y-p.y);
      return unit(incoming.x+outgoing.x,incoming.y+outgoing.y);
    });
    const output = [];
    const segments = closed ? n : n-1;
    for (let i=0;i<segments;i++) {
      const j=(i+1)%n, a=points[i], b=points[j];
      output.push(a);
      const d=length(a,b);
      if (d<.7 || d>35 || (!closed && b.time-a.time>.5)) continue;
      const chord=unit(b.x-a.x,b.y-a.y);
      // Limit each control point's perpendicular offset from the sampled chord.
      // The curve stays in their convex hull, including at an abrupt hairpin.
      const handle = tangent => {
        const cross = Math.abs(chord.x*tangent.y-chord.y*tangent.x);
        return Math.min(d/3,(closed ? .95 : .55)/Math.max(cross,.0001));
      };
      const left=tangents[i], right=tangents[j];
      const h1=handle(left), h2=handle(right);
      const cx=a.x+h1*left.x, cy=a.y+h1*left.y;
      const ex=b.x-h2*right.x, ey=b.y-h2*right.y;
      const steps=Math.min(80,Math.ceil(d/.6));
      for (let step=1;step<steps;step++) {
        const t=step/steps, u=1-t;
        const q={
          x:u*u*u*a.x+3*u*u*t*cx+3*u*t*t*ex+t*t*t*b.x,
          y:u*u*u*a.y+3*u*u*t*cy+3*u*t*t*ey+t*t*t*b.y,
        };
        if (!closed) {
          q.time=a.time+(b.time-a.time)*t;
          q.speed=a.speed+(b.speed-a.speed)*t;
        }
        output.push(q);
      }
    }
    if (!closed) output.push(points[n-1]);
    return output;
  }

  // Find the local part of an independently recorded closed edge in world metres.
  // Heading disambiguates crossing/nearby sections. The edge itself is never fitted to a lap.
  function edgeSection(edge, p, heading) {
    let vertices = edgeCache.get(edge);
    if (!vertices) {
      vertices = smoothPolyline(edge.map(([x,z]) => ({x,y:-z})),true);
      edgeCache.set(edge,vertices);
    }
    let best = null;
    for (let i=0;i<vertices.length;i++) {
      const a=vertices[i], b=vertices[(i+1)%vertices.length];
      const span=length(a,b);
      if (!span) continue;
      const dx=(b.x-a.x)/span, dy=(b.y-a.y)/span;
      if (dx*heading.x+dy*heading.y < .25) continue;
      const along=Math.max(0,Math.min(span,(p.x-a.x)*dx+(p.y-a.y)*dy));
      const foot={x:a.x+along*dx,y:a.y+along*dy};
      const distance=length(p,foot);
      if (!best || distance<best.distance) best={i,foot,distance};
    }
    if (!best || best.distance>30) return null;
    function walk(step) {
      const out=[];
      let last=best.foot, travelled=0, i=best.i+(step>0?1:0);
      while (travelled<205 && out.length<vertices.length) {
        const point=vertices[(i+vertices.length)%vertices.length];
        out.push(point);
        travelled+=length(last,point);
        last=point;
        i=(i+step+vertices.length)%vertices.length;
      }
      return out;
    }
    return {points:walk(-1).reverse().concat(walk(1)),foot:best.foot,distance:best.distance};
  }
  function build(laps, lap, time, track) {
    const anchor = selectBend(lap,time);
    if (!anchor) return null;
    const {p,run} = anchor;
    const heading = direction(run,p,10);
    const axis = direction(run,p,42);
    const a=sample(run,p.s-42), b=sample(run,p.s+42);
    // Rotate the local view until the apex faces the top, preserving handedness.
    if ((p.y-(a.y+b.y)/2)*axis.x-(p.x-(a.x+b.x)/2)*axis.y>0) {
      axis.x *= -1; axis.y *= -1;
    }
    const scale=6.2;
    const project = q => ({...q, x:320+((q.x-p.x)*axis.x+(q.y-p.y)*axis.y)*scale,
      y:155+((q.y-p.y)*axis.x-(q.x-p.x)*axis.y)*scale});
    const lines=[];
    for (const [index,item] of laps.entries()) {
      const hit = item === lap ? anchor : match(item,p,heading);
      if (!hit) continue;
      const from=Math.max(0,hit.p.s-145), to=Math.min(hit.run.at(-1).s,hit.p.s+145);
      const pts=[sample(hit.run,from),...hit.run.filter(q=>q.s>from && q.s<to),sample(hit.run,to)];
      lines.push({lap:item,color:lapColor(index), points:smoothPolyline(pts).map(project)});
    }
    const selected=lines.find(l=>l.lap===lap);
    const source = Object.hasOwn(circuitEdges,track) ? circuitEdges[track] : null;
    const boundaries = source?.map(edge => edgeSection(edge,p,heading));
    let surface = null;
    if (boundaries?.every(Boolean)) {
      const [one,two] = boundaries;
      const edges = boundaries.map(edge => edge.points.map(project));
      const arcMid = {x:(a.x+b.x)/2, y:(a.y+b.y)/2};
      const inward = {x:arcMid.x-p.x, y:arcMid.y-p.y};
      const toward = edge => (edge.foot.x-p.x)*inward.x + (edge.foot.y-p.y)*inward.y;
      const inner = toward(one)>toward(two) ? 0 : 1;
      surface = {edges,inner};
      if (track!=='Monaco' && Math.hypot(inward.x,inward.y)>3) {
        surface.measure = {point:project(p),foot:project(boundaries[inner].foot),
          distance:boundaries[inner].distance};
      }
    }
    const origin=project({x:0,y:0});
    const mapTransform='matrix('+[axis.x*scale,-axis.y*scale,axis.y*scale,axis.x*scale,origin.x,origin.y].join(' ')+')';
    // Drag targets use recorded frames; the interpolated vertices are for rendering.
    const frames=run.filter(q=>Math.abs(q.s-p.s)<=145).map(project);
    return {lines,selected,surface,time:p.time,mapTransform,frames};
  }
  function lapColor(index) {
    return palette[index] || 'hsl(' + Math.round(index*137.508 % 360) + ' 80% 77%)';
  }

  function anchorAt(lap, time) {
    const run = runs(lap).find(r => r[0].time <= time && r.at(-1).time >= time);
    if (!run) return null;
    let lo = 0, hi = run.length-1;
    while (lo < hi) {
      const mid = (lo+hi) >> 1;
      if (run[mid].time < time) lo = mid+1;
      else hi = mid;
    }
    const a = run[Math.max(0,lo-1)], b = run[lo];
    const k = (time-a.time)/(b.time-a.time || 1);
    const p = sample(run, a.s + k*(b.s-a.s));
    return {p, heading:direction(run,p,10)};
  }
  return {build, runs, lapColor, anchorAt, match, smoothPolyline};
})();
