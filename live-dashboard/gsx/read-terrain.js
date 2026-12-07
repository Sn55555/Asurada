// Read only the resource table and the physics fragment(s) of the selected file.
importScripts('./vendor/fzstd.js','./circuit-code.js');
const decoder=new TextDecoder();
const text=(bytes,a,b)=>decoder.decode(bytes.subarray(a,b)).replace(/\0+$/,'');
function check(ok,message='游戏文件结构不受支持或不完整') { if(!ok) throw Error(message); }
const layers=[
  [['DDT+','DDTC'],'#827f8d'],[['CON+'],'#aaa398'],[['HDG+'],'#bda281'],
  [['GRS+'],'#749251'],[['ASTR'],'#689584'],[['METL'],'#999da1'],
  [['SDT+'],'#454153'],[['MKNG'],'#eee9dc'],[['RMBL','RMBO','BUMP'],'#f2e6cd']
];
const materialIndex=new Map(layers.flatMap(([codes],i)=>codes.map(c=>[c,i])));

async function terrainBytes(file,code) {
  const head=new DataView(await file.slice(0,56).arrayBuffer());
  check(head.getUint32(0)===0x4552504b && head.getInt32(4,true)===3);
  const dataStart=Number(head.getBigUint64(32,true)), count=head.getInt32(48,true);
  check(head.getBigUint64(16,true)===48n && dataStart>=56 && dataStart<=Math.min(file.size,64*1024*1024));
  const bytes=new Uint8Array(await file.slice(56,dataStart).arrayBuffer()), table=new DataView(bytes.buffer);
  let pos=0;
  for (let i=0;i<count;i++) {
    const nameLen=table.getInt16(pos+4,true);
    check(nameLen>0);
    const name=text(bytes,pos+6,pos+6+nameLen);
    const type=pos+6+nameLen;
    const n=table.getUint8(type+20);
    const fragments=type+21;
    pos=fragments+n*33+16;
    check(pos<=bytes.length);
    if(!text(bytes,type,type+16).startsWith('TRN') || !name.endsWith('?context=physics_terrain')) continue;
    // Reverse layouts may reference the forward track's shared terrain.
    const resourceCode=circuitCode(name.match(/\/tracks\/([^/]+)\//i)?.[1]?.toLowerCase());
    check([code,code.replace(/_reverse$/,'')].includes(resourceCode), '赛道文件名与内部标识不一致');
    const chunks=[];
    let total=0;
    for(let f=0;f<n;f++) {
      const o=fragments+33*f;
      const start=dataStart+Number(table.getBigUint64(o+4,true));
      const size=Number(table.getBigUint64(o+12,true)), mode=table.getUint8(o+24);
      const packed=Number(table.getBigUint64(o+25,true));
      check(start>=dataStart && start+packed<=file.size && total+size<=256*1024*1024);
      const raw=new Uint8Array(await file.slice(start,start+packed).arrayBuffer());
      let result=raw;
      if(mode===16 || mode===17) result=fzstd.decompress(raw,new Uint8Array(size));
      check(result.length===size);
      chunks.push(result);total+=size;
    }
    if(chunks.length===1)return chunks[0];
    const joined=new Uint8Array(total);let offset=0;
    for(const chunk of chunks){joined.set(chunk,offset);offset+=chunk.length;}
    return joined;
  }
  throw Error('文件中没有此布局的地面物理网格');
}

// Shared triangle edges cancel. Trace the remaining directed edges, keeping
// hole windings and disconnected polygons instead of interpolating boundaries.
function edge(edges,a,b){
  if(a===b)return;
  const rev=b+';'+a;
  const opposite=edges.get(rev);
  if(opposite){
    if(--opposite.count===0)edges.delete(rev);
    return;
  }
  const key=a+';'+b,prior=edges.get(key);
  if(prior)prior.count++;
  else edges.set(key,{a,b,count:1});
}
function contours(edges) {
  const next=new Map();
  for(const {a,b,count} of edges.values()){
    if(!next.has(a))next.set(a,[]);
    for(let i=0;i<count;i++)next.get(a).push(b);
  }
  const loops=[];
  while(next.size){
    const start=next.keys().next().value;
    let p=start;const loop=[];
    do{
      loop.push(p);const choices=next.get(p);
      if(!choices)break;
      const end=choices.pop();if(!choices.length)next.delete(p);p=end;
    }while(p!==start);
    if(loop.length>=3 && p===start)loops.push(loop);
  }
  return loops;
}
function stripeEdge(loop) {
  const xy=loop.map(p=>p.split(',').map(Number));
  function far(i){
    let index=i,dist=0;
    xy.forEach(([x,y],j)=>{const d=(xy[i][0]-x)**2+(xy[i][1]-y)**2;if(d>dist){index=j;dist=d;}});
    return index;
  }
  const a=far(0),b=far(a);
  const side=a<=b?loop.slice(a,b+1):loop.slice(a).concat(loop.slice(0,b+1));
  return 'M'+side.join(' ');
}
function vectorize(bytes){
  const d=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
  const u=o=>d.getUint32(o,true), fl=o=>d.getFloat32(o,true);
  check(text(bytes,0,4)==='JPAK');
  const count=u(8);check(count>0 && 32+count*32<=bytes.length);
  const groups=new Map();
  let xmin=Infinity,ymin=Infinity,xmax=-Infinity,ymax=-Infinity,faces=0,roadFaces=0;
  for(let i=0;i<count;i++){
    const row=32+i*32, pos=u(row+8),end=pos+u(row+4);
    check(end<=bytes.length && end-pos>=144 && [0x20002,0x20004].includes(u(pos)));
    const nt=u(pos+28),nv=u(pos+32),verts=pos+u(pos+40),tri=pos+u(pos+56);
    check(verts>=pos+144 && verts+16*nv<=tri && tri+4*nt<=end);
    const types=Array.from({length:8},(_,j)=>materialIndex.get(text(bytes,pos+80+j*4,pos+84+j*4)));
    const v=Array.from({length:nv},(_,j)=>{
      const o=verts+j*16,x=fl(o),h=fl(o+4),y=-fl(o+8);
      check([x,y,h].every(Number.isFinite));
      return {x,y,h,key:Number(x.toFixed(2))+','+Number(y.toFixed(2))};
    });
    for(let t=0;t<nt;t++){
      const off=tri+4*t,flags=bytes[off],layer=types[(flags>>2)&7];if(layer===undefined)continue;
      const n=((flags&3)<<8)+bytes[off+1], a=v[n],b=v[n+bytes[off+2]],c=v[n+bytes[off+3]];
      check(a&&b&&c);
      const dx=b.x-a.x,dy=b.y-a.y,dh=b.h-a.h,ex=c.x-a.x,ey=c.y-a.y,eh=c.h-a.h;
      const area=dx*ey-dy*ex;
      if(Math.abs(area)<=.5*Math.hypot(area,dh*ex-dx*eh,dy*eh-dh*ey))continue;
      faces++;if(layer===6)roadFaces++;
      xmin=Math.min(xmin,a.x,b.x,c.x);xmax=Math.max(xmax,a.x,b.x,c.x);
      ymin=Math.min(ymin,a.y,b.y,c.y);ymax=Math.max(ymax,a.y,b.y,c.y);
      const key=Math.floor((a.h+b.h+c.h)/12)*layers.length+layer;
      if(!groups.has(key))groups.set(key,{layer,edges:new Map()});
      const mesh=groups.get(key).edges;
      const p=area>0?b:c,q=area>0?c:b;
      edge(mesh,a.key,p.key);edge(mesh,p.key,q.key);edge(mesh,q.key,a.key);
    }
  }
  check(roadFaces>0 && xmax>xmin && ymax>ymin,'没有识别出可行驶路面');
  const content=[];
  for(const [key,{layer,edges}] of [...groups].sort(([a],[b])=>a-b)){
    const rings=contours(edges);if(!rings.length)continue;
    const path=rings.map(loop=>'M'+loop.join(' ')+'Z').join('');
    content.push('<path d="'+path+'" fill="'+layers[layer][1]+'"/>');
    if(layer===8){
      const id='k'+(key<0?'n':'p')+Math.abs(key);
      content.push('<clipPath id="'+id+'"><path d="'+path+'"/></clipPath><path clip-path="url(#'+id+')" d="'+rings.map(stripeEdge).join('')+'" fill="none" stroke="#b84f54" stroke-width="12" stroke-dasharray="2.4 2.4"/>');
    }
  }
  const box=[Math.floor(xmin)-1,Math.floor(ymin)-1,Math.ceil(xmax)-Math.floor(xmin)+2,Math.ceil(ymax)-Math.floor(ymin)+2];
  const blob=new Blob(['<svg xmlns="http://www.w3.org/2000/svg" viewBox="'+box.join(' ')+'"><g id="surfaces">',...content,'</g></svg>'],{type:'image/svg+xml'});
  return {box,blob,faces,roadFaces};
}
self.onmessage=async({data:{file,code}})=>{
  try{const result=vectorize(await terrainBytes(file,code));self.postMessage({code,...result,includesDDTC:true});}
  catch(error){self.postMessage({error:error.message||'赛道读取失败'});}
};
