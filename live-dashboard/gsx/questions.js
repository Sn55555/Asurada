(() => {
  if (!document.documentElement.hasAttribute('data-local-telemetry')) return;
  const button = document.getElementById('ask-toggle');
  const panel = document.getElementById('ask-panel');
  const status = document.getElementById('ask-status');
  const headTime = document.getElementById('head-qa-time');
  const turns = document.getElementById('ask-turns');
  const labels = {
    preparing: '正在准备 8B 和日语语音…',
    opening_mic: '正在打开麦克风。首次使用请允许 Asurada Voice 的麦克风与语音识别权限。',
    listening: '正在听，可以用中文提问。',
    thinking: '已收到问题，8B 正在回答…',
    synthesizing: '正在合成日语…', speaking: '正在播放日语回答…',
    stopping: '正在结束问答…', stopped: '问答已结束。'
  };
  let owner, timer;
  const handoffKey = 'gsx-qa-navigation';
  let transferUntil = 0, stopping = false;
  let version = 0;
  let lastTurns = '';
  button.hidden = false;

  function render(snapshot) {
    status.textContent = snapshot.error || labels[snapshot.phase] || '';
    const current = snapshot.turns?.at(-1);
    const ms = current?.latency_ms;
    headTime.textContent = Number.isFinite(ms) ? '首声 ' + (ms / 1000).toFixed(2) + ' 秒 · ' + (ms > 3000 ? '超过 3 秒' : '3 秒内') : '';
    headTime.classList.toggle('slow', ms > 3000);
    document.dispatchEvent(new CustomEvent('qa-caption', {detail: snapshot.phase === 'speaking' && current?.first_ms && !current.interrupted && !current.completed ? (current.answer_zh || '中文字幕生成中…') : ''}));
    const played = snapshot.turns?.findLast(turn => turn.first_ms && turn.answer_zh && (turn.completed || turn === current && snapshot.phase === 'speaking'));
    if (played) document.dispatchEvent(new CustomEvent('qa-spoken-caption', {detail: {text: played.answer_zh, at: played.first_ms}}));
    const json = JSON.stringify([snapshot.turns || [], ['error', 'stopped', 'stopping'].includes(snapshot.phase)]);
    if (lastTurns === json) return;
    lastTurns = json;
    const stick = turns.scrollTop + turns.clientHeight >= turns.scrollHeight - 10;
    const expanded = new Set([...turns.querySelectorAll('details[open]')].map(el => el.dataset.turn));
    const nodes = (snapshot.turns || []).map((turn, index) => {
      const li = document.createElement('li');
      for (const [cls, text] of [['ask-zh', '你：' + turn.question], ['ask-ja', turn.answer_ja], ['ask-zh', turn.answer_zh]]) {
        if (!text) continue;
        const el = document.createElement('p');
        el.className = cls;
        el.textContent = text;
        if (cls === 'ask-ja') el.lang = 'ja';
        li.append(el);
      }
      if (turn.interrupted) {
        const note = document.createElement('p');
        note.className = 'ask-time';
        note.textContent = '问答已让出电台，本次回答未播完。';
        li.append(note);
      }
      if (turn.asr_candidates?.length) {
        const details = document.createElement('details');
        details.dataset.turn = String(index);
        details.open = expanded.has(String(index));
        const summary = document.createElement('summary');
        summary.textContent = '识别候选（' + turn.asr_candidates.length + ' 条）';
        details.append(summary);
        for (const candidate of turn.asr_candidates) {
          const item = document.createElement('div');
          item.textContent = candidate.text;
          for (const segment of candidate.segments || []) {
            if (!segment.alternatives?.length) continue;
            const alt = document.createElement('small');
            alt.textContent = '　' + segment.text + ' 的备选：' + segment.alternatives.join('、');
            item.append(alt);
          }
          details.append(item);
        }
        li.append(details);
      }
      if (turn.resolved_question) {
        const resolved = document.createElement('p');
        resolved.className = 'ask-zh';
        resolved.textContent = '确认后的问题：' + turn.resolved_question;
        li.append(resolved);
      }
      const latency = document.createElement('span');
      latency.className = 'ask-time';
      if (Number.isFinite(turn.latency_ms)) {
        const slow = turn.latency_ms > 3000;
        latency.classList.toggle('slow', slow);
        latency.textContent = '问完到首声 ' + (turn.latency_ms / 1000).toFixed(2) + ' 秒 · ' + (slow ? '超过 3 秒' : '3 秒内');
        latency.title = turn.end_source + '至所选输出设备首个有声帧的设备端估算';
      } else if (turn.first_ms) {
        latency.textContent = '已开口 · 缺少可靠的问句结束时间';
      } else {
        latency.textContent = ['error', 'stopped', 'stopping'].includes(snapshot.phase) ? '未确认开口' : '等待回答开口';
      }
      li.append(latency);
      return li;
    });
    turns.replaceChildren(...nodes);
    if (stick) turns.scrollTop = turns.scrollHeight;
  }
  function finish() {
    clearTimeout(timer);
    owner = undefined;
    transferUntil = 0;
    stopping = false;
    document.dispatchEvent(new CustomEvent('qa-caption', {detail: ''}));
    document.dispatchEvent(new CustomEvent('qa-session', {detail: ''}));
    button.disabled = false;
    button.textContent = '开始问答';
    button.setAttribute('aria-pressed', 'false');
  }
  async function request(action, token) {
    const opts = action === 'status' ? {headers: {'X-Conversation': token}} :
      {method: 'POST', body: token};
    const res = await fetch('/api/qa/' + action, {...opts, cache: 'no-store'});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '问答连接中断。');
    return data;
  }
  async function sync(action, id, token) {
    try {
      const data = await request(action, token);
      if (id !== version) return;
      render(data);
      if (data.phase === 'error' || data.phase === 'stopped') return finish();
      timer = setTimeout(() => sync('status', id, token), 320);
    } catch (err) {
      if (id !== version) return;
      navigator.sendBeacon('/api/qa/stop', token);
      status.textContent = err.message;
      finish();
    }
  }
  function connect(token, action) {
    owner = token;
    document.dispatchEvent(new CustomEvent('qa-session', {detail: owner}));
    button.textContent = '结束问答';
    button.setAttribute('aria-pressed', 'true');
    panel.hidden = false;
    panel.open = panel.contains(status);
    render({phase: 'preparing', turns: []});
    sync(action, ++version, owner);
  }
  button.addEventListener('click', () => {
    clearTimeout(timer);
    if (!owner) return connect(crypto.randomUUID(), 'start');
    stopping = true;
    button.disabled = true;
    status.textContent = labels.stopping;
    sync('stop', ++version, owner);
  });
  // Carry an already opened microphone only when navigating within this cockpit tab.
  window.addEventListener('click', event => {
    transferUntil = 0;
    if (!owner || stopping || event.defaultPrevented || event.button !== 0 ||
        event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest?.('a[href]');
    if (!link || (link.target && link.target !== '_self') || link.hasAttribute('download')) return;
    const url = new URL(link.href);
    if (url.origin !== location.origin || url.pathname === location.pathname ||
        !['/', '/index.html', '/debug', '/debug.html'].includes(url.pathname)) return;
    try {
      const time = Date.now();
      sessionStorage.setItem(handoffKey, JSON.stringify({path: url.pathname, token: owner, time}));
      transferUntil = time + 5000;
    } catch {}
  }, {capture: true});
  window.addEventListener('pagehide', () => {
    if (owner && (stopping || Date.now() >= transferUntil)) navigator.sendBeacon('/api/qa/stop', owner);
    ++version;
    finish();
  });
  function resume() {
    let handoff;
    try {
      handoff = JSON.parse(sessionStorage.getItem(handoffKey));
      sessionStorage.removeItem(handoffKey);
    } catch { return; }
    if (!owner && handoff?.path === location.pathname && Date.now() - handoff.time < 12000)
      connect(handoff.token, 'status');
  }
  resume();
  window.addEventListener('pageshow', event => { if (event.persisted) resume(); });
})();
