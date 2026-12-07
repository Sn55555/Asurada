export function makeHeadRenderer(canvas) {
  // Outlines are in the TV episode 2 cockpit shot's frame coordinates.
  const layer = document.createElement('canvas');
  layer.width = canvas.width;
  layer.height = canvas.height;
  const shell = layer.getContext('2d');
  const live = canvas.getContext('2d');

  function useFrameCoordinates(context) {
    context.setTransform(3, 0, 0, 3, -507, -33);
    context.lineJoin = 'round';
    context.lineCap = 'round';
  }

  function gradient(context, y, bottom, stops) {
    const finish = context.createLinearGradient(0, y, 0, bottom);
    for (const [offset, color] of stops) finish.addColorStop(offset, color);
    return finish;
  }

  function shape(context, outline, fill, edge, width = 1) {
    const path = typeof outline === 'string' ? new Path2D(outline) : outline;
    if (fill) {
      context.fillStyle = fill;
      context.fill(path);
    }
    if (edge) {
      context.strokeStyle = edge;
      context.lineWidth = width;
      context.stroke(path);
    }
  }

  function ellipse(context, x, y, rx, ry, fill, edge, width, angle = 0) {
    const path = new Path2D();
    path.ellipse(x, y, rx, ry, angle, 0, Math.PI * 2);
    shape(context, path, fill, edge, width);
  }

  const axis = 327;
  const left = new Path2D('M190 60 H285 V96 H190 Q183 96 183 89 V67 Q183 60 190 60 Z');
  const right = new Path2D();
  right.addPath(left, new DOMMatrix([-1, 0, 0, 1, 2 * axis, 0]));
  const segmentWidth = 17.6;
  const segmentPitch = 19.2;
  const firstSegmentX = 265.4;
  const redWindows = [
    { clip: left, x: firstSegmentX, step: -segmentPitch },
    { clip: right, x: 2 * axis - firstSegmentX - segmentWidth, step: segmentPitch },
  ];
  const lensOffsets = [[0, -22], [-22, 0], [22, 0], [0, 22]];

  useFrameCoordinates(shell);
  shape(shell, 'M231 106 Q251 111 275 110 H379 Q404 111 423 106 L433 120 Q413 122 405 132 H249 Q240 122 221 120 Z',
    gradient(shell, 106, 135, [[0, '#575363'], [1, '#3f4050']]), '#232530', 1.3);
  shape(shell, 'M252 128 H402', null, '#686471', 0.75);

  shape(shell, 'M192 60 C218 33 269 16 327 16 C385 16 436 33 462 60 L452 106 Q426 109 412 121 Q400 132 386 132 H268 Q254 132 242 121 Q228 109 202 106 Z',
    gradient(shell, 16, 132, [[0, '#66668a'], [0.41, '#5b5d7e'], [1, '#4a4a66']]), '#282635', 1.4);
  shape(shell, 'M195 57 Q245 22 312 17 Q265 19 246 42 L234 60 Z', '#747495');
  shape(shell, 'M459 57 Q409 22 342 17 Q389 19 408 42 L420 60 Z', '#505373');
  shape(shell, 'M214 107 Q241 112 256 130 L278 132 L271 110 Z M440 107 Q413 112 398 130 L376 132 L383 110 Z',
    '#585777');
  shape(shell, 'M201 57 Q263 63 283 51 Q300 29 327 29 Q354 29 371 51 Q391 63 453 57',
    null, '#353347', 0.95);

  for (const [x, y, rx, ry, angle] of [[260, 35.8, 18, 4.9, -0.62], [axis, 20.6, 19, 3.4, 0], [394, 35.8, 18, 4.9, 0.62]]) {
    ellipse(shell, x, y, rx, ry, '#101116', '#302f42', 0.75, angle);
    ellipse(shell, x, y + 1.3, rx * 0.76, ry * 0.46, '#262638', null, 0, angle);
  }

  const windowRim = gradient(shell, 54, 102, [[0, '#8e8b8e'], [0.5, '#66646e'], [1, '#88838d']]);
  const blackGlass = gradient(shell, 60, 96, [[0, '#101018'], [0.72, '#0c0b11'], [1, '#171622']]);
  for (const mirrored of [false, true]) {
    shell.save();
    if (mirrored) {
      shell.translate(axis * 2, 0);
      shell.scale(-1, 1);
    }
    shape(shell, 'M189 54 H291 V102 H189 Q176 102 176 92 V64 Q176 54 189 54 Z',
      windowRim, '#32313d', 1.4);
    shape(shell, 'M187 56 H285 M178.6 92 V64 Q178.6 60 183 59', null, '#a9a2a5', 1);
    shape(shell, left, blackGlass, '#343244', 1.1);
    shape(shell, 'M186 81 Q219 77 257 88 L282 92 V94 H190 Q186 94 186 88 Z', '#09090c');
    shape(shell, 'M190 62 H281 M189 97 H280', null, '#686471', 0.8);
    shell.restore();
  }

  ellipse(shell, axis, 82, 46, 47.2, '#343146', '#262533', 1.1);
  ellipse(shell, axis, 77.7, 44.4, 45.5,
    gradient(shell, 33, 123, [[0, '#a09da0'], [0.45, '#85838a'], [1, '#686671']]), '#383640', 1.4);
  ellipse(shell, axis, 77.7, 41.1, 42.1, null, '#b5afb0', 0.95);
  ellipse(shell, axis, 77.7, 37.6, 38.4, '#09090b', '#4c4a54', 1);
  shape(shell, 'M296 105 L294 108 M358 105 L360 108', null, '#4a474f', 1.05);

  function lightRedWindow({ clip, x, step }, level) {
    live.save();
    live.clip(clip);
    // Reach the end segments on normal speech peaks while leaving the glass dark in silence.
    const segmentLevel = Math.max(0, Math.min(1, (level - .014) / .23)) * 5;
    for (let index = 0; index < 5; index++) {
      const signal = segmentLevel - index;
      const power = Math.max(0, Math.min(1, signal));
      if (power === 0) continue;
      const barX = x + index * step;
      const barY = 63.5;
      const height = 29;
      const bar = new Path2D();
      bar.roundRect(barX, barY, segmentWidth, height, 1.4);
      const red = gradient(live, barY, barY + height, [
        [0, '#ee222b'], [0.31, '#ff3834'], [0.75, '#ff292b'], [1, '#e52135'],
      ]);
      live.globalAlpha = power;
      live.shadowColor = '#ff1425';
      live.shadowBlur = 26;
      shape(live, bar, red);
      live.shadowBlur = 11;
      shape(live, bar, red);
    }
    live.restore();
  }

  function lightLens(x, y, voice, band, angle) {
    const power = Math.min(1, voice * 0.38 + band * 0.83);
    ellipse(live, x, y, 10, 10.4, '#122419', '#647368', 0.6, 0.14);
    live.save();
    live.translate(x, y);
    live.rotate(angle);
    live.scale(1.45, 1.45);
    const glass = live.createRadialGradient(-1.8, -1.5, 0, 0, 0, 6.1);
    glass.addColorStop(0, '#6cb95e');
    glass.addColorStop(0.53, '#2d8241');
    glass.addColorStop(0.79, '#216143');
    glass.addColorStop(1, '#102e23');
    ellipse(live, 0, 0, 6, 6.33, glass, '#1d4a2c', 0.65);
    ellipse(live, 0.75, 0.1, 3.35, 3.5, null, '#78bb63', 0.62);
    ellipse(live, 0.75, 0.1, 1.8, 1.9, '#173d27', '#4b9b52', 0.53);
    shape(live, 'M-5.5 0.5 Q-5.4 -4.8 -1.15 -5.6 Q-2 -2.2 -3.72 0.2 Z', '#cce4c7');
    shape(live, 'M1.6 4.84 Q4.2 3.45 4.75 0.5 L5.4 1 Q4.9 4.3 2.42 5.48 Z', '#6a9e73');
    live.restore();

    if (power > 0) {
      const glow = live.createRadialGradient(x, y, 0, x, y, 12.6);
      glow.addColorStop(0, '#eeffd0');
      glow.addColorStop(0.3, '#bcff8e');
      glow.addColorStop(0.5, '#77ff5ad9');
      glow.addColorStop(1, '#36ef6400');
      live.globalAlpha = power;
      ellipse(live, x, y, 12.6, 12.6, glow);
      live.globalAlpha = 1;
    }
  }

  // TV02 04:11.282 and 04:12.074. Two held drawings at 7°, then one each
  // at 16° and 35°, followed by fifteen frames back in the cross position.
  const turnDegrees = [7, 7, 16, 35];
  let cycleStart = null;

  return ([level, ...bands], now = 0, speaking = level > 0.014) => {
    if (!speaking) cycleStart = null;
    else if (cycleStart === null) cycleStart = now;
    const frame = cycleStart === null ? -1 : Math.floor((now - cycleStart) * 24 / 1001) % 19;
    const turn = (turnDegrees[frame] || 0) * Math.PI / 180;

    live.resetTransform();
    live.clearRect(0, 0, canvas.width, canvas.height);
    live.drawImage(layer, 0, 0);
    useFrameCoordinates(live);
    for (const window of redWindows) lightRedWindow(window, level);
    lensOffsets.forEach(([dx, dy], index) => {
      const x = axis + dx * Math.cos(turn) - dy * Math.sin(turn);
      const y = 77.7 + dx * Math.sin(turn) + dy * Math.cos(turn);
      lightLens(x, y, level, bands[index], turn + index * Math.PI / 13);
    });
  };
}
