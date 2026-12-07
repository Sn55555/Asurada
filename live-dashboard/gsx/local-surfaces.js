// Derived 2D maps belong to this browser and are shared with the replay screen.
const circuitStore = (() => {
  const codes=new Set();
  const db=new Promise((resolve,reject)=>{
    const op=indexedDB.open('asurada-circuit-surfaces',1);
    op.onupgradeneeded=()=>op.result.createObjectStore('maps',{keyPath:'code'});
    op.onsuccess=()=>resolve(op.result);
    op.onerror=()=>reject(op.error);
  });
  async function request(method,key) {
    const database=await db;
    return new Promise((resolve,reject)=>{
      const tx=database.transaction('maps',method==='put'?'readwrite':'readonly');
      const table=tx.objectStore('maps');
      const op=method==='getAllKeys'?table.getAllKeys():table[method](key);
      tx.oncomplete=()=>resolve(op.result);
      tx.onabort=()=>reject(tx.error||Error('浏览器无法保存赛道图'));
    });
  }
  const ready=request('getAllKeys').then(keys=>keys.forEach(code=>codes.add(code))).catch(()=>{});
  async function hosted(code) {
    const response = await fetch('./' + code + '-surfaces.svg');
    if (!response.ok) throw Error('地面图加载失败');
    const blob = await response.blob();
    const svg = new DOMParser().parseFromString(await blob.text(), 'image/svg+xml').documentElement;
    const box = (svg.getAttribute('viewBox') || '').trim().split(/[\s,]+/).map(Number);
    if (svg.localName !== 'svg' || box.length !== 4 || !box.every(Number.isFinite) || box[2] <= 0 || box[3] <= 0)
      throw Error('地面图坐标范围无效');
    return {box, blob};
  }
  return {ready,codes,hosted,get:code=>request('get',code),async put(map){await request('put',map);codes.add(map.code);}};
})();
