(() => {
  const screen = document.querySelector('.analysis-display');
  const windows = [...screen.querySelectorAll('.crt-window')];
  const storageKey = 'asurada.monitorWindows.v1';
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(storageKey)) || {}; } catch {}
  const clamp = value => Math.min(1, Math.max(0, value));
  function persist() {
    try { localStorage.setItem(storageKey, JSON.stringify(saved)); } catch {}
  }
  function raise(panel) {
    windows.forEach(node => node.classList.toggle('front-window', node === panel));
  }
  for (const panel of windows) {
    const handle = panel.querySelector('h3');
    const key = handle.textContent;
    const size = panel.querySelector('.window-size');
    const entry = saved[key] && typeof saved[key] === 'object' ? saved[key] : {};
    saved[key] = entry;
    function position(x, y) {
      entry.x = clamp(x);
      entry.y = clamp(y);
      const left = entry.x * 100, top = entry.y * 100;
      Object.assign(panel.style, {
        left: left + '%', top: top + '%', right: 'auto', bottom: 'auto',
        transform: 'translate(' + -left + '%,' + -top + '%)',
      });
    }
    function move(left, top) {
      const bounds = screen.getBoundingClientRect();
      const rect = panel.getBoundingClientRect();
      position((left-bounds.left)/Math.max(1,bounds.width-rect.width),
        (top-bounds.top)/Math.max(1,bounds.height-rect.height));
    }
    function setSize(large) {
      entry.large = large;
      panel.classList.toggle('window-large',large);
      size.setAttribute('aria-pressed', String(large));
      const label = (large ? '缩小' : '放大') + size.dataset.windowName + '窗口';
      size.setAttribute('aria-label',label);
      size.title = label;
      size.textContent = large ? '−' : '+';
    }
    setSize(entry.large === true);
    if (Number.isFinite(entry.x) && Number.isFinite(entry.y)) position(entry.x,entry.y);
    function toggleSize() {
      const rect = panel.getBoundingClientRect();
      move(rect.left,rect.top);
      setSize(!entry.large);
      raise(panel);
      persist();
    }
    size.addEventListener('click',toggleSize);
    handle.addEventListener('dblclick',toggleSize);
    panel.addEventListener('pointerdown',()=>raise(panel));
    panel.addEventListener('focusin',()=>raise(panel));
    let drag;
    handle.addEventListener('pointerdown', event => {
      if (event.button !== 0 || drag) return;
      const rect = panel.getBoundingClientRect();
      drag = {id:event.pointerId, dx:event.clientX-rect.left, dy:event.clientY-rect.top};
      handle.setPointerCapture(event.pointerId);
    });
    handle.addEventListener('pointermove', event => {
      if (event.pointerId !== drag?.id) return;
      move(event.clientX-drag.dx,event.clientY-drag.dy);
    });
    handle.addEventListener('lostpointercapture', event => {
      if (event.pointerId !== drag?.id) return;
      drag = null;
      persist();
    });
    handle.addEventListener('keydown', event => {
      const dir = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];
      if (!dir) return;
      event.preventDefault();
      const rect = panel.getBoundingClientRect();
      const step = event.shiftKey ? 16 : 4;
      move(rect.left+dir[0]*step,rect.top+dir[1]*step);
      persist();
    });
  }
})();
