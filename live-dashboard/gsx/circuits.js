(async()=>{
  const el=id=>document.getElementById(id);
  const layouts=[
    ['melbourne','澳大利亚 · 墨尔本'],['shanghai','中国 · 上海'],['suzuka','日本 · 铃鹿'],
    ['bahrain','巴林 · 萨基尔'],['jeddah','沙特阿拉伯 · 吉达'],['miami','美国 · 迈阿密'],
    ['imola','意大利 · 伊莫拉'],['monaco','摩纳哥 · 蒙特卡洛'],['catalunya','西班牙 · 巴塞罗那'],
    ['montreal','加拿大 · 蒙特利尔'],['austria','奥地利 · 红牛环'],['silverstone','英国 · 银石'],
    ['spa_francorchamps','比利时 · 斯帕'],['hungaroring','匈牙利 · 亨格罗宁'],['zandvoort','荷兰 · 赞德沃特'],
    ['monza','意大利 · 蒙扎'],['baku','阿塞拜疆 · 巴库'],['singapore','新加坡 · 滨海湾'],
    ['texas','美国 · 奥斯汀'],['mexico','墨西哥 · 墨西哥城'],['brazil','巴西 · 英特拉格斯'],
    ['las_vegas','美国 · 拉斯维加斯'],['losail','卡塔尔 · 卢赛尔'],['abu_dhabi','阿联酋 · 亚斯码头'],
    ['silverstone_reverse','银石 · 反向'],['austria_reverse','红牛环 · 反向'],['zandvoort_reverse','赞德沃特 · 反向'],
    ['madrid','西班牙 · 马德里']
  ];
  const names=new Map(layouts), select=el('track'), viewer=el('viewer'), ground=el('ground');
  let code=circuitCode(location.hash.slice(1))||'shanghai', version=0, url, base, cx, cy, zoom=1;
  await circuitStore.ready;
  function options(){
    const extras=[...new Set([...surfaceCodes,...circuitStore.codes].map(circuitCode))].filter(k=>!names.has(k));
    select.replaceChildren();
    const groups=[['2025 赛季',layouts.slice(0,24)],['反向布局',layouts.slice(24,27)],['2026 赛季包',layouts.slice(27)],['安装目录中的其他布局',extras.map(k=>[k,k])]];
    let ready=0,total=0;
    for(const [title,entries] of groups){
      if(!entries.length)continue;
      const group=document.createElement('optgroup');group.label=title;
      for(const [id,label] of entries){
        const present=storedCircuitKey(surfaceCodes,id)||storedCircuitKey(circuitStore.codes,id);
        group.append(new Option(label+(present?' · 已有地面图':' · 待导入'),id));
        ready+=Number(Boolean(present));total++;
      }
      select.append(group);
    }
    if(![...select.options].some(o=>o.value===code))code='shanghai';
    select.value=code;el('coverage').value=ready+' / '+total+' 个布局已有地面图';
    el('pack').hidden=!circuitStore.codes.size;
  }
  function draw(){
    if(!base)return;
    const w=base[2]/zoom,h=base[3]/zoom;
    cx=Math.max(base[0],Math.min(base[0]+base[2],cx));cy=Math.max(base[1],Math.min(base[1]+base[3],cy));
    viewer.setAttribute('viewBox',[cx-w/2,cy-h/2,w,h].join(' '));
    el('less').disabled=zoom<=1;el('more').disabled=zoom>=64;
  }
  function reset(){if(!base)return;zoom=1;cx=base[0]+base[2]/2;cy=base[1]+base[3]/2;draw();}
  function magnify(f,p={x:cx,y:cy}){
    if(!base)return;
    const old=zoom;zoom=Math.min(64,Math.max(1,zoom*f));
    if(zoom===1){reset();return;}
    cx=p.x+(cx-p.x)*old/zoom;cy=p.y+(cy-p.y)*old/zoom;draw();
  }
  const pos=e=>new DOMPoint(e.clientX,e.clientY).matrixTransform(viewer.getScreenCTM().inverse());
  let drag;
  viewer.onpointerdown=e=>{if(drag || e.button!==0)return;drag={id:e.pointerId,p:pos(e)};viewer.setPointerCapture(e.pointerId);};
  viewer.onpointermove=e=>{if(drag?.id!==e.pointerId)return;const p=pos(e);cx+=drag.p.x-p.x;cy+=drag.p.y-p.y;draw();};
  viewer.onlostpointercapture=()=>{drag=null;};
  viewer.onwheel=e=>{e.preventDefault();magnify(Math.exp(-Math.max(-170,Math.min(170,e.deltaY))*.006),pos(e));};
  viewer.ondblclick=e=>magnify(2,pos(e));el('fit').onclick=reset;el('more').onclick=()=>magnify(2);el('less').onclick=()=>magnify(.5);
  async function show(){
    const rev=++version;drag=null;base=null;viewer.setAttribute('hidden','');el('empty').hidden=false;
    document.querySelector('.tools').hidden=true;ground.removeAttribute('href');
    if(url){URL.revokeObjectURL(url);url=null;}
    el('source').textContent=names.get(code)||code;
    const localKey=storedCircuitKey(circuitStore.codes,code), hostedKey=storedCircuitKey(surfaceCodes,code);
    if(!hostedKey&&!localKey){el('empty').textContent='等待导入 '+code+'_common.erp';return;}
    el('empty').textContent='正在读取地面图…';
    try{
      let map=localKey ? await circuitStore.get(localKey) : null;
      // Older local Monaco imports omit DDTC. Use the refreshed hosted map until reimport.
      if(!map || (code==='monaco' && hostedKey && !map.includesDDTC))
        map=await circuitStore.hosted(hostedKey);
      if(rev!==version)return;
      base=map.box;url=URL.createObjectURL(map.blob);
      ['x','y','width','height'].forEach((k,i)=>ground.setAttribute(k,base[i]));ground.setAttribute('href',url);
      viewer.removeAttribute('hidden');el('empty').hidden=true;document.querySelector('.tools').hidden=false;reset();
    }catch(e){if(rev===version)el('empty').textContent=e.message;}
  }
  select.onchange=()=>{code=select.value;location.hash=code;show();};
  window.onhashchange=()=>{const next=circuitCode(location.hash.slice(1));if(next!==code){code=next;options();show();}};
  options();show();
  function decode(file,id){
    return new Promise((resolve,reject)=>{
      const worker=new Worker('./read-terrain.js?v=ddtc');
      worker.onmessage=({data})=>{worker.terminate();data.error?reject(Error(data.error)):resolve(data);};
      worker.onerror=e=>{worker.terminate();reject(Error(e.message||'地图读取失败'));};
      worker.postMessage({file,code:id});
    });
  }
  el('folder').onchange=async e=>{
    const input=e.target,files=[...input.files].filter(f=>/^[a-z0-9_]+_common\.erp$/i.test(f.name));
    input.value='';input.disabled=true;el('failures').replaceChildren();
    let ok=0;
    for(const [i,file] of files.entries()){
      const id=circuitCode(file.name.toLowerCase().replace(/_common\.erp$/,''));
      el('feedback').textContent='正在读取 '+(names.get(id)||id)+' · '+(i+1)+' / '+files.length;
      try{
        const map=await decode(file,id);await circuitStore.put(map);ok++;
        if(ok===1){code=id;history.replaceState(null,'','#'+code);}
        options();if(code===id)await show();
      }catch(error){const li=document.createElement('li');li.textContent=file.name+' · '+error.message;el('failures').append(li);}
    }
    input.disabled=false;
    el('feedback').textContent=files.length?'已保存 '+ok+' / '+files.length+' 个赛道文件':'目录中没有找到 *_common.erp';
  };
  el('pack').onclick=async()=>{
    const button=el('pack');button.disabled=true;
    try{
      const chunks=[];
      for(const id of new Set([...circuitStore.codes].map(circuitCode))){
        const {blob}=await circuitStore.get(storedCircuitKey(circuitStore.codes,id));
        const header=new Uint8Array(512),enc=new TextEncoder();
        const field=(offset,value)=>header.set(enc.encode(value),offset);
        field(0,id+'-surfaces.svg');field(100,'0000644');field(108,'0000000');field(116,'0000000');
        field(124,blob.size.toString(8).padStart(11,'0'));field(136,'00000000000');
        field(148,'        ');field(156,'0');field(257,'ustar');field(263,'00');
        field(148,header.reduce((a,b)=>a+b,0).toString(8).padStart(6,'0')+'\0 ');
        chunks.push(header,blob,new Uint8Array((512-blob.size%512)%512));
      }
      chunks.push(new Uint8Array(1024));const tar=new Blob(chunks);
      const gzip=typeof CompressionStream!=='undefined';
      const out=gzip?await new Response(tar.stream().pipeThrough(new CompressionStream('gzip'))).blob():tar;
      const href=URL.createObjectURL(out),a=document.createElement('a');a.href=href;a.download='F1-25-赛道地图.tar'+(gzip?'.gz':'');a.click();setTimeout(()=>URL.revokeObjectURL(href),60000);
    }catch(e){el('feedback').textContent=e.message;}finally{button.disabled=false;}
  };
})();
