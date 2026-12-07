// Replay names use spaces; original game archives use underscores.
function physicsMapCode(track) {
  const code=String(track).trim().toLowerCase().replace(/[ -]+/g,'_');
  return storedCircuitKey(surfaceCodes,code)||storedCircuitKey(circuitStore.codes,code);
}

// The overview and every overlay use the same game-world coordinates.
function createLapMap(onPick) {
  const el = id => document.getElementById(id);
  const svg = el('lap-map');
  const borders = el('course-borders'), traces = el('course-lines'), car = el('course-car');
  const paths = new WeakMap();
  const clamp = (v,lo,hi) => Math.min(hi,Math.max(lo,v));
  let session, lap, bounds, cx=0, cy=0, zoom=1, height=1, width=1, lastTime=0;
  const scene=el('world-scene'), pins=el('sector-pins');
  let animation=0, surfaceUrl, surfaceRevision=0;
  function viewport() {
    if (!bounds || !svg.clientHeight) return;
    const ratio=svg.clientWidth/svg.clientHeight;
    height=Math.max(bounds.h,bounds.w/ratio)*1.56/zoom;
    width=height*ratio;
    cx=clamp(cx,bounds.x-bounds.w/2,bounds.x+bounds.w/2);
    cy=clamp(cy,bounds.y-bounds.h/2,bounds.y+bounds.h/2);
    svg.setAttribute('viewBox',[cx-width/2,cy-height/2,width,height].join(' '));
    el('map-zoom').value=Number(zoom.toFixed(1))+'×';
    el('zoom-out').disabled=zoom<=1;
    el('zoom-in').disabled=zoom>=64;
    const scale=height/svg.clientHeight;
    for (const pin of pins.children) pin.setAttribute('transform',
      'translate('+pin.dataset.x+' '+pin.dataset.y+') scale('+scale+' '+scale+')');
    paintCar(lastTime);
  }
  function stopCamera() { cancelAnimationFrame(animation); }
  function reset() {
    stopCamera();
    if (!bounds) return;
    zoom=1; cx=bounds.x; cy=bounds.y+ .12*Math.max(bounds.h,bounds.w/(svg.clientWidth/svg.clientHeight || 1)); viewport();
  }
  function zoomAt(next,anchor={x:cx,y:cy}) {
    stopCamera();
    const previous=zoom;
    zoom=clamp(next,1,64);
    if (zoom===1) return reset();
    cx=anchor.x+(cx-anchor.x)*previous/zoom;
    cy=anchor.y+(cy-anchor.y)*previous/zoom;
    viewport();
  }
  function frameAt(time) {
    const anchor=lineMonitor.anchorAt(lap,time);
    if (!anchor || !bounds || !svg.clientHeight) return;
    stopCamera();
    const targetZoom=clamp(zoom*height/140,1,64);
    const startZoom=zoom, startX=cx, startY=cy, start=performance.now();
    const targetX=anchor.p.x, targetY=anchor.p.y+10;
    const duration=matchMedia('(prefers-reduced-motion: reduce)').matches?0:550;
    function step(now) {
      const t=duration?clamp((now-start)/duration,0,1):1;
      const ease=t*t*(3-2*t);
      zoom=startZoom*Math.pow(targetZoom/startZoom,ease);
      const move=Math.abs(targetZoom-startZoom)<.001?ease:(1/startZoom-1/zoom)/(1/startZoom-1/targetZoom);
      cx=startX+(targetX-startX)*move; cy=startY+(targetY-startY)*move;
      viewport();
      if(t<1) animation=requestAnimationFrame(step);
    }
    step(start);
  }
  function markSectors() {
    pins.replaceChildren();
    if (!lap.sectorStarts) return;
    lap.sectorStarts.forEach((time,index)=>{
      const p=lineMonitor.anchorAt(lap,time)?.p;
      if (!p) return;
      const marker=document.createElementNS(svg.namespaceURI,'g');
      marker.dataset.x=p.x; marker.dataset.y=p.y;
      const dot=document.createElementNS(svg.namespaceURI,'circle');
      dot.setAttribute('r',3);
      const label=document.createElementNS(svg.namespaceURI,'text');
      label.setAttribute('x',6); label.setAttribute('y',-6); label.textContent='S'+(index+1);
      marker.append(dot,label); pins.append(marker);
    });
  }
  function path(d,stroke,weight) {
    const node=document.createElementNS(svg.namespaceURI,'path');
    for (const [k,v] of Object.entries({d,stroke,'stroke-width':weight,'vector-effect':'non-scaling-stroke',fill:'none','stroke-linejoin':'round','stroke-linecap':'round'})) node.setAttribute(k,v);
    return node;
  }
  // The source records the two white lines. Draw the illustrative kerbs on
  // the landward side of the curving edge, independently of all recorded laps.
  function kerbStripes(ring, opposite, stripes) {
    const distances=[0];
    for (let i=0;i<ring.length;i++) {
      const a=ring[i], b=ring[(i+1)%ring.length];
      distances.push(distances[i]+Math.hypot(b.x-a.x,b.y-a.y));
    }
    const total=distances.at(-1), count=Math.floor(total/3);
    if (count<18) return;
    const samples=[];
    let j=0;
    for (let i=0;i<count;i++) {
      const dist=i*total/count;
      while (j+1<ring.length && distances[j+1]<=dist) j++;
      const a=ring[j],b=ring[(j+1)%ring.length];
      const k=(dist-distances[j])/(distances[j+1]-distances[j] || 1);
      samples.push({x:a.x+k*(b.x-a.x),y:a.y+k*(b.y-a.y)});
    }
    const strip=samples.map((p,i)=>{
      const a=samples[(i+count-6)%count], b=samples[(i+6)%count];
      const dx=b.x-a.x,dy=b.y-a.y, length=Math.hypot(dx,dy) || 1;
      let nx=dy/length, ny=-dx/length;
      const bend=nx*(a.x+b.x-2*p.x)+ny*(a.y+b.y-2*p.y);
      if (Math.abs(bend)<1.8) return null;
      // Locate the opposing border on the same heading, including at crossovers.
      let closest=Infinity,side=0;
      for (let k=0;k<opposite.length;k++) {
        const q=opposite[k], r=opposite[(k+1)%opposite.length];
        const ex=r.x-q.x,ey=r.y-q.y,len=Math.hypot(ex,ey);
        if (!len || (ex*dx+ey*dy)<.55*len*length) continue;
        const t=clamp(((p.x-q.x)*ex+(p.y-q.y)*ey)/(len*len),0,1);
        const ox=p.x-q.x-t*ex, oy=p.y-q.y-t*ey;
        const d=ox*ox+oy*oy;
        if (d<closest) {closest=d; side=Math.sign(ox*nx+oy*ny);}
      }
      if (closest>35*35 || bend*side<=0) return null;
      const width=1.9*Math.min(1,(Math.abs(bend)-1.8)/1.6);
      return {x:p.x+side*nx*width,y:p.y+side*ny*width};
    });
    for (let i=0;i<count;i++) {
      const next=(i+1)%count;
      if (!strip[i] || !strip[next]) continue;
      stripes[i%2].push(trackLine([samples[i],samples[next],strip[next],strip[i]])+'Z');
    }
  }

  function select(next,active) {
    if (active!==lap) focusedTime=null;
    lap=active;
    if (next===session) {markSectors();viewport();return;}
    session=next;
    const surface=physicsMapCode(next.track);
    svg.parentElement.classList.toggle('physics-map',Boolean(surface));
    el('survey-credit').hidden=!surface;
    markSectors();
    const edges=Object.hasOwn(circuitEdges,next.track) ? circuitEdges[next.track] : [];
    let xmin=Infinity,xmax=-Infinity,ymin=Infinity,ymax=-Infinity;
    function extend(x,y) {
      xmin=Math.min(xmin,x); xmax=Math.max(xmax,x); ymin=Math.min(ymin,y); ymax=Math.max(ymax,y);
    }
    for (const item of next.laps) for (const run of lineMonitor.runs(item)) for (const p of run) extend(p.x,p.y);
    const rings=edges.map(edge=>edge.map(([x,z])=>({x,y:-z})));
    const ground=el('physics-ground');
    const revision=++surfaceRevision;
    ground.removeAttribute('href');
    if(surfaceUrl){URL.revokeObjectURL(surfaceUrl);surfaceUrl=null;}
    if(surface) {
      // Keep paint and clip paths in one SVG document, positioned in game coordinates.
      const mapRequest=surfaceCodes.has(surface) ? circuitStore.hosted(surface) : circuitStore.get(surface);
      mapRequest.then(map=>{
        if(revision!==surfaceRevision || !map)return;
        ['x','y','width','height'].forEach((key,i)=>ground.setAttribute(key,map.box[i]));
        surfaceUrl=URL.createObjectURL(map.blob);
        ground.setAttribute('href',surfaceUrl);
      }).catch(()=>{if(revision===surfaceRevision)el('notice').textContent='赛道地面图读取失败。';});
    }
    const outlines=[], stripes=[[],[]], areas=[];
    borders.replaceChildren(...rings.map((ring,i)=>{
      let area=0;
      ring.forEach((p,j)=>{
        extend(p.x,p.y);
        const next=ring[(j+1)%ring.length];
        area+=p.x*next.y-next.x*p.y;
      });
      areas.push(Math.abs(area));
      const smooth=lineMonitor.smoothPolyline(ring,true);
      const outline=trackLine(smooth)+'Z';
      outlines.push(outline);
      if (!surface && rings.length===2) kerbStripes(smooth,rings[1-i],stripes);
      return path(outline,'#eee9dc',.85);
    }));
    el('sheet-infield').setAttribute('d',surface?'':(outlines[areas.indexOf(Math.min(...areas))] || ''));
    const pavement=outlines.join(' ');
    el('sheet-road').setAttribute('d',pavement);
    el('sheet-white-lines').setAttribute('d',pavement);
    el('kerb-light').setAttribute('d',stripes[0].join(' '));
    el('kerb-red').setAttribute('d',stripes[1].join(' '));
    bounds=Number.isFinite(xmin) ? {x:(xmin+xmax)/2,y:(ymin+ymax)/2,w:Math.max(10,xmax-xmin),h:Math.max(10,ymax-ymin)} : null;
    reset();
  }
  function draw(selected) {
    traces.replaceChildren(...session.laps.flatMap((item,index)=>{
      if (!selected.has(item)) return [];
      if (!paths.has(item)) paths.set(item,lineMonitor.runs(item).map(run=>trackLine(lineMonitor.smoothPolyline(run))).join(' '));
      return path(paths.get(item),lineMonitor.lapColor(index),item===lap?2.1:1.6);
    }));
  }
  function paintCar(time) {
    lastTime=time;
    const anchor=lap && lineMonitor.anchorAt(lap,time);
    car.setAttribute('visibility',anchor?'visible':'hidden');
    if (!anchor || !svg.clientHeight) return;
    const {p,heading}=anchor;
    car.setAttribute('transform','translate('+p.x+' '+p.y+') rotate('+(Math.atan2(heading.y,heading.x)*180/Math.PI+90)+') scale('+height/svg.clientHeight+')');
  }
  function world(x,y) {
    return new DOMPoint(x,y).matrixTransform(scene.getScreenCTM().inverse());
  }
  function pick(x,y) {
    if (!lap) return;
    const target=world(x,y);
    let best=Infinity,time;
    for (const run of lineMonitor.runs(lap)) for (let i=1;i<run.length;i++) {
      const a=run[i-1],b=run[i],dx=b.x-a.x,dy=b.y-a.y;
      const k=clamp(((target.x-a.x)*dx+(target.y-a.y)*dy)/(dx*dx+dy*dy || 1),0,1);
      const distance=Math.hypot(target.x-a.x-k*dx,target.y-a.y-k*dy);
      if (distance<best) {best=distance;time=a.time+k*(b.time-a.time);}
    }
    if (Number.isFinite(time)) { onPick(time); focusedTime=time; }
  }
  const pointers=new Map();
  let moved=false, focusedTime=null;
  const pairGap=()=>{const [a,b]=pointers.values();return Math.hypot(a.x-b.x,a.y-b.y);};
  svg.addEventListener('pointerdown',e=>{
    if (e.button!==0) return;
    stopCamera();
    if (!pointers.size) moved=false;
    pointers.set(e.pointerId,{x:e.clientX,y:e.clientY,startX:e.clientX,startY:e.clientY});
    if (pointers.size>1) moved=true;
    svg.setPointerCapture(e.pointerId);
  });
  svg.addEventListener('pointermove',e=>{
    const old=pointers.get(e.pointerId);
    if (!old || !bounds) return;
    const gap=pointers.size===2 ? pairGap():0;
    const dx=e.clientX-old.x,dy=e.clientY-old.y;
    old.x=e.clientX;old.y=e.clientY;
    if (Math.hypot(old.x-old.startX,old.y-old.startY)>3) moved=true;
    if (gap>0) {
      const [a,b]=pointers.values();
      zoomAt(zoom*pairGap()/gap,world((a.x+b.x)/2,(a.y+b.y)/2));
    } else if (moved && zoom>1) {
      cx-=dx*width/svg.clientWidth;cy-=dy*height/svg.clientHeight;viewport();
      svg.classList.add('is-panning');
    }
  });
  svg.addEventListener('pointerup',e=>{
    if (!pointers.has(e.pointerId)) return;
    if (!moved) pick(e.clientX,e.clientY);
    pointers.delete(e.pointerId);svg.classList.remove('is-panning');
  });
  svg.addEventListener('lostpointercapture',e=>{pointers.delete(e.pointerId);svg.classList.remove('is-panning');});
  svg.addEventListener('wheel',e=>{
    if (!bounds) return;
    e.preventDefault();
    zoomAt(zoom*Math.exp(-clamp(e.deltaY,-160,160)*.007),world(e.clientX,e.clientY));
  },{passive:false});
  function enlarge() {
    const focus=focusedTime!==null && lap && lineMonitor.anchorAt(lap,focusedTime);
    if (focus) {cx=focus.p.x; cy=focus.p.y; focusedTime=null;}
    zoomAt(zoom*2);
  }
  el('zoom-in').onclick=enlarge;
  svg.addEventListener('keydown',e=>{
    if (!bounds) return;
    const pan={ArrowLeft:[-.15,0],ArrowRight:[.15,0],ArrowUp:[0,-.15],ArrowDown:[0,.15]}[e.key];
    if (pan && zoom>1) {cx+=pan[0]*width;cy+=pan[1]*height;viewport();}
    else if (e.key==='+' || e.key==='=') enlarge();
    else if (e.key==='-') zoomAt(zoom/2);
    else if (e.key==='Home') reset();
    else return;
    e.preventDefault();
  });
  el('zoom-out').onclick=()=>zoomAt(zoom/2);
  new ResizeObserver(viewport).observe(svg);
  return {select,draw,paintCar,reset,viewport,frameAt,stopCamera};
}
