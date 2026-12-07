// Device layout imported from the Asurada cockpit instrument canvas.
export function makeInstrumentRenderer(ctx, cx, cy, radius) {
  const scale = radius / 496;
  let previousPaint = 0;
  const state = {smoothSpeed: 0, smoothRpm: 0, smoothErs: 0, smoothFuel: 0, pedalHistory: {throttle: [], brake: []}};

  const SPEED_SCALE_EXPONENT = 1.9;
  const SPEED_SCALE_BLEND = 0.6;
  const SHIFT_LIGHT_START_RPM = 10800;
  const SHIFT_LIGHT_PEAK_RPM = 13400;
  const SHIFT_LIGHT_PULSE_RPM = 13000;
  function lerp(current, target, alpha) {
    return current + (target - current) * alpha;
  }

  function smoothTowards(current, target, baseAlpha, boostAlpha, maxDelta, frames) {
    const delta = Math.abs((target || 0) - (current || 0));
    const normalized = Math.max(0, Math.min(1, delta / maxDelta));
    const alpha = Math.max(0, Math.min(1, baseAlpha + normalized * boostAlpha));
    return lerp(current, target, 1 - (1 - alpha) ** frames);
  }

  function clamp01(value) {
    return Math.max(0, Math.min(1, Number.isFinite(value) ? value : 0));
  }

  function drawBackground() {
    const g = ctx.createRadialGradient(600, 520, 60, 600, 600, 560);
    g.addColorStop(0, '#18153f');
    g.addColorStop(0.36, '#0c0f2c');
    g.addColorStop(0.72, '#070917');
    g.addColorStop(1, '#010208');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(600, 600, 560, 0, Math.PI * 2);
    ctx.fill();

    const vignette = ctx.createRadialGradient(600, 600, 260, 600, 600, 620);
    vignette.addColorStop(0, 'rgba(0,0,0,0)');
    vignette.addColorStop(1, 'rgba(0,0,0,0.46)');
    ctx.fillStyle = vignette;
    ctx.beginPath();
    ctx.arc(600, 600, 560, 0, Math.PI * 2);
    ctx.fill();
  }

  const TV_FACE = { x: 242.24, y: 202.71, radius: 186.13, scale: 496 / 186.13 };
  const TV_COLOR = {
    white: '#d7daca',
    cyan: '#7bfbd1',
    trace: '#b6ed96',
    chart: '#609838',
    amber: '#d09830',
    coral: '#e44028',
    green: '#639a38',
    yellow: '#fdf9bc',
  };

  function drawReferenceFace(payload) {
    ctx.save();
    ctx.translate(600, 600);
    ctx.scale(TV_FACE.scale, TV_FACE.scale);
    ctx.translate(-TV_FACE.x, -TV_FACE.y);
    ctx.beginPath();
    ctx.arc(TV_FACE.x, TV_FACE.y, TV_FACE.radius, 0, Math.PI * 2);
    ctx.clip();

    const blackGlass = ctx.createRadialGradient(219, 152, 3, 244, 207, 188);
    blackGlass.addColorStop(0, '#101611');
    blackGlass.addColorStop(0.48, '#0c0b0d');
    blackGlass.addColorStop(1, '#070709');
    ctx.fillStyle = blackGlass;
    ctx.fillRect(53, 12, 379, 379);

    phosphorSpill(161, 292, 118, '#a32632', 0.33);
    phosphorSpill(244, 236, 44, '#a9d8ae', 0.24);
    drawMainDial(payload);
    drawWarningBars(payload);
    drawWavePanels(payload);
    drawTyrePanel(payload);
    drawResourcePanel(payload);
    drawCenterColumn(payload);
    drawBottomLabels(payload);
    ctx.restore();
  }

  function drawMainDial(payload) {
    const x = 242;
    const y = 125;
    const radius = 85;
    const hubRadius = 42;
    const dialStart = Math.PI / 2;
    const sweep = 320 / 360 * Math.PI * 11 / 6;
    const dialEnd = dialStart + sweep;
    const plaqueEnd = dialEnd % (Math.PI * 2);
    const speed = Number.isFinite(payload.car.speed_kph) ? state.smoothSpeed : 0;
    const needle = speedToDialAngle(speed, dialStart, sweep);
    const white = TV_COLOR.white;

    for (const [start, end] of [[0.91, 1.11], [1.19, 1.42], [1.52, 1.74]]) {
      drawArc(x, y, 99, Math.PI * start, Math.PI * end, '#647839', 0.85);
    }
    strokePath([[223, 29], [225, 34]], '#839946', 1.7);
    strokePath([[249, 25], [249, 35], [261, 35], [282, 43]], '#788a4b', 0.9);
    strokePath([[332, 90], [340, 87], [346, 87]], '#686938', 1.1);

    if (needle > dialStart + 0.001) {
      phosphorSpill(177, 153, 58, '#60eeae', 0.24);
      ctx.save();
      ctx.shadowBlur = 25 * scale;
      ctx.shadowColor = '#59f8b5';
      fillRingSegment(x, y, hubRadius + 1, radius - 3, dialStart, needle, TV_COLOR.cyan, 0.68);
      ctx.restore();
      fillRingSegment(x, y, hubRadius, radius - 2, dialStart, needle, TV_COLOR.cyan, 1);
      ctx.save();
      ctx.globalAlpha = 0.075;
      ctx.strokeStyle = '#113e32';
      ctx.lineWidth = 0.42;
      ctx.beginPath();
      for (let angle = dialStart; angle < needle; angle += Math.PI / 116) {
        const inner = polar(x, y, hubRadius + 1, angle);
        const outer = polar(x, y, radius - 2.5, angle);
        ctx.moveTo(inner.x, inner.y);
        ctx.lineTo(outer.x, outer.y);
      }
      ctx.stroke();
      ctx.restore();
      if (speed > 301) {
        const warmStart = Math.min(needle, speedToDialAngle(301, dialStart, sweep));
        fillRingSegment(x, y, hubRadius, radius - 2, warmStart, needle, '#ead166', 0.54);
      }
    }

    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.font = '550 9.4px Helvetica Neue';
    ctx.fillStyle = white;
    for (let kph = 0; kph < 360; kph += 40) {
      const angle = speedToDialAngle(kph, dialStart, sweep);
      const tip = polar(x, y, radius - 0.5, angle);
      const tail = polar(x, y, radius - 6.4, angle);
      const illuminated = angle <= needle && needle > dialStart + 0.001;
      ctx.fillStyle = illuminated ? '#183c32' : white;
      strokePath([[tip.x, tip.y], [tail.x, tail.y]], ctx.fillStyle, 1);
      const label = polar(x, y, radius - 14.4, angle);
      ctx.fillText(String(kph), label.x - (kph === 0 ? 6.6 : 0), label.y);
    }
    ctx.restore();

    drawArc(x, y, radius, dialStart, dialEnd, white, 2);
    drawArc(x, y, hubRadius, 0, Math.PI * 2, white, 2.1);
    drawArc(x, y, hubRadius - 3.1, 0, Math.PI * 2, '#989a89', 0.65);
    drawDisc(x, y, 6.3, '#cfd2c8', 3);
    drawArc(x, y, 4.2, 0, Math.PI * 2, '#899594', 1);
    faceText(Number.isFinite(payload.car.speed_kph) ? 'KPH' : 'KPH —', x, y - 16, 12.3, white, '450');

    fillRingSegment(x, y, 14.5, radius, plaqueEnd, dialStart, '#151416', 1);
    drawArc(x, y, radius, plaqueEnd, dialStart, white, 2);
    drawArc(x, y, 14.5, plaqueEnd, dialStart, white, 2);
    for (const angle of [plaqueEnd, dialStart]) {
      const a = polar(x, y, 14.5, angle);
      const b = polar(x, y, radius, angle);
      strokePath([[a.x, a.y], [b.x, b.y]], white, 1.8, 4);
    }
    ['#a8bf54', '#e5c34f', '#e78936', '#e05c38', '#d4b996'].forEach((color, index) => {
      const from = dialStart - 0.16 - index * 0.156;
      fillRingSegment(x, y, 18.5, 39 + index * 0.8, from - 0.125, from, color, 1);
    });

    ctx.save();
    ctx.translate(271, 168);
    ctx.rotate(-0.58);
    ctx.font = '700 10.5px Helvetica Neue';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    ctx.strokeStyle = '#672a21';
    ctx.lineWidth = 1.25;
    ctx.strokeText('ATTACK', 0, 0);
    ctx.fillStyle = '#dc724f';
    ctx.fillText('ATTACK', 0, 0);
    ctx.restore();

    if (Number.isFinite(payload.car.speed_kph)) {
      const a = polar(x, y, hubRadius, needle);
      const b = polar(x, y, radius - 2, needle);
      strokePath([[a.x, a.y], [b.x, b.y]], '#f5f5df', 1.65, 6);
    }
    for (const offset of [-13, 13]) {
      fillPolygon([[x + offset - 7, 214], [x + offset + 7, 214], [x + offset, 218.3]], '#be4435');
    }
  }

  function speedToDialAngle(speed, start, sweep) {
    const unit = clamp01(speed / 360);
    const scaled = unit * (1 - SPEED_SCALE_BLEND) + unit ** SPEED_SCALE_EXPONENT * SPEED_SCALE_BLEND;
    return start + sweep * scaled;
  }

  // This stack uses separately traced silhouettes, not equally spaced rectangles.
  const RPM_FACES = [
    [[118, 74.5], [155, 85.7], [153.5, 88.3], [116.3, 78.2]],
    [[115.7, 79.2], [154.5, 89], [152.8, 91.9], [113.8, 83.5]],
    [[113, 84.1], [154, 92.9], [152.1, 95.5], [111.3, 88.2]],
    [[110.5, 88.9], [153.5, 96], [151.1, 98.6], [109, 93.1]],
    [[108, 93.6], [151.5, 99.1], [148.5, 101.3], [106.8, 97.3]],
    [[106.5, 97.8], [148.9, 101.5], [146.7, 103.1], [105.3, 101.5]],
  ];

  function drawWarningBars(payload) {
    strokePath([[136, 64], [143, 68]], '#c7c4ae', 1.45, 3);
    strokePath([[152, 72], [159, 76]], '#bdb8a4', 1.25, 3);
    const rpm = state.smoothRpm;
    const level = clamp01((rpm - SHIFT_LIGHT_START_RPM) / (SHIFT_LIGHT_PEAK_RPM - SHIFT_LIGHT_START_RPM)) * RPM_FACES.length;
    const pulse = rpm >= SHIFT_LIGHT_PULSE_RPM ? 0.84 + 0.16 * Math.abs(Math.sin(Date.now() / 85)) : 1;
    if (level > 0) {
      phosphorSpill(128, 94, 42, '#e9c454', 0.38 * level / RPM_FACES.length);
      phosphorSpill(125, 91, 25, '#fff292', 0.24 * level / RPM_FACES.length);
    }
    if (payload.car.drs_open) phosphorSpill(96, 135, 34, '#9bf1a1', 0.23);
    RPM_FACES.forEach(face => fillPolygon(face, '#5b4d29'));
    for (let step = 0; step < RPM_FACES.length; step++) {
      const amount = clamp01(level - step);
      if (!amount) continue;
      const [a, b, c, d] = RPM_FACES[RPM_FACES.length - 1 - step];
      const upper = [lerp(a[0], b[0], amount), lerp(a[1], b[1], amount)];
      const lower = [lerp(d[0], c[0], amount), lerp(d[1], c[1], amount)];
      ctx.save();
      ctx.globalAlpha = pulse;
      fillPolygon([a, upper, lower, d], step >= 4 ? '#f8ed96' : TV_COLOR.yellow, 15);
      ctx.restore();
    }
    phosphorSpill(123, 112, 28, '#ef5523', 0.23);
    fillPolygon([[101, 109], [146, 108], [146, 115], [100, 116]], '#e96836', 16);
    const redRail = [[328, 107], [351, 103], [378, 102], [393, 102]];
    phosphorSpill(368, 101, 29, '#cf2330', 0.24);
    phosphorSpill(386, 102, 15, '#d12a25', 0.17);
    phosphorPath(redRail, '#dc4842', '#dc251d', 1.55, 0.38);
    const drsTrace = [[73.7, 150.1], [125.8, 149.2], [147.7, 129.5], [155.8, 127.8]];
    phosphorPath(drsTrace, '#c5e6a8', '#8bd678', 1.02, 0.45);
    phosphorTile(81, 127, 32, 15, 'DRS', payload.car.drs_open ? '#c9f6af' : '#465e3b', 6.4,
      payload.car.drs_open ? 0.34 : 0.025);
    fillPolygon([[144, 194], [166, 194], [173, 201], [144, 201]], '#bf8f2e', 3);

    const gear = Number(payload.car.gear) || 0;
    const active = gear > 0 ? Math.min(4, Math.ceil(gear / 2)) : 0;
    const gears = [
      { center: [72, 213], endPoints: [[76.5, 225], [81.3, 240]] },
      { center: [90, 196], endPoints: [[93.3, 207], [95.4, 237]] },
      { center: [110, 184], endPoints: [[112.6, 195], [112.1, 216]] },
      { center: [132, 171], endPoints: [[131.3, 181], [136, 205]] },
    ];
    gears.forEach(({ center: [x, y], endPoints }, index) => {
      const current = index + 1 === active;
      const reached = index + 1 <= active;
      const [[startX, startY], [endX, endY]] = endPoints;
      const line = ctx.createLinearGradient(startX, startY, endX, endY);
      line.addColorStop(0, current ? '#f7d698' : '#b1a09a');
      line.addColorStop(0.38, current ? '#d39a53' : '#6b5b55');
      line.addColorStop(1, 'rgba(100, 75, 66, 0)');
      strokePath(endPoints, line, current ? 1 : 0.73);
      if (current) phosphorSpill(x, y, 15, '#f2a74d', 0.25);
      drawDisc(x, y, 6.4, current ? '#edaa53' : reached ? '#cf7338' : '#452a1a', current ? 12 : 2);
      drawArc(x, y, 4.5, 0, Math.PI * 2, current ? '#ffe4a2' : '#9c4f27', 0.9);
      faceText(String(index + 1), x, y + 0.7, 6.6, reached ? '#3f2112' : '#c47b4a', '700');
    });
  }

  function pedalValue(value) {
    return Number.isFinite(value) && value >= 0 && value <= 1 ? value : null;
  }

  function updatePedalHistory(car, reset = false) {
    for (const channel of ['throttle', 'brake']) {
      const history = state.pedalHistory[channel];
      if (reset) history.length = 0;
      history.push(pedalValue(car[channel]));
      if (history.length > 32) history.shift();
    }
  }

  const SCOPE_EDGE_RADIUS = 168.5;

  function scopeRightAt(y) {
    const offset = y - TV_FACE.y;
    return TV_FACE.x + Math.sqrt(SCOPE_EDGE_RADIUS ** 2 - offset ** 2);
  }

  function drawWavePanels(payload) {
    drawWavePanel(349, 125, 162,
      'THROTTLE', pedalValue(payload.car.throttle), state.pedalHistory.throttle, '#d6fac0');
    drawWavePanel(349, 170, 207,
      'BRAKE', pedalValue(payload.car.brake), state.pedalHistory.brake, '#ffb98d');
  }

  function drawWavePanel(left, top, bottom, title, value, samples, trace) {
    const topAngle = Math.asin((top - TV_FACE.y) / SCOPE_EDGE_RADIUS);
    const bottomAngle = Math.asin((bottom - TV_FACE.y) / SCOPE_EDGE_RADIUS);
    const topRight = scopeRightAt(top);
    const plotEnd = Math.min(scopeRightAt(top + 11), scopeRightAt(top + 28)) - 3;
    const plotWidth = plotEnd - left - 4;
    phosphorSpill((left + topRight) / 2, top + 19, 38, '#91cf59', 0.16);
    ctx.save();

    const fill = ctx.createLinearGradient(left, top, left, bottom);
    fill.addColorStop(0, '#57932e');
    fill.addColorStop(0.14, '#62963e');
    fill.addColorStop(0.62, '#7bac58');
    fill.addColorStop(1, TV_COLOR.chart);
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.moveTo(left, top);
    ctx.lineTo(topRight, top);
    ctx.arc(TV_FACE.x, TV_FACE.y, SCOPE_EDGE_RADIUS, topAngle, bottomAngle);
    ctx.lineTo(left - 1, bottom);
    ctx.closePath();
    ctx.fill();
    ctx.clip();

    for (const offset of [10, 19, 28]) {
      const y = top + offset;
      strokePath([[left, y], [scopeRightAt(y), y]], '#6e9448', 0.35);
    }
    const y = sample => top + 28 - 17 * sample;
    ctx.strokeStyle = trace;
    ctx.shadowColor = trace;
    ctx.shadowBlur = 7 * scale;
    ctx.lineWidth = 0.98;
    ctx.beginPath();
    let connected = false;
    samples.forEach((sample, index) => {
      if (sample === null) {
        connected = false;
        return;
      }
      const x = plotEnd - plotWidth * (samples.length - 1 - index) / 31;
      if (connected) ctx.lineTo(x, y(sample));
      else ctx.moveTo(x, y(sample));
      connected = true;
    });
    ctx.stroke();
    if (value !== null) drawDisc(plotEnd, y(value), 0.9, trace);
    ctx.shadowBlur = 0;
    faceText(title, (left + topRight) / 2, top + 5.2, 5.1, '#253c1a', '700', topRight - left - 8);
    faceText(value === null ? '—' : `${Math.round(value * 100)}%`, scopeRightAt(top + 32) - 12, top + 32.1, 6.2, '#eff8d5', '650', 22);
    ctx.restore();
  }

  function drawTyrePanel(payload) {
    const x = 167;
    const y = 276.5;
    const radius = 57;
    const wear = payload.tyres.wear_pct_corners || [];
    const temperature = payload.tyres.surface_temperature_c || [];
    ctx.save();
    drawDisc(x, y, radius, '#2b1118');
    ctx.clip();
    drawSpokes(x, y, 49, [0.17, 0.79, 1.16, 1.84], '#dab2a5');
    [[136, 222], [172, 222], [136, 282], [172, 282]].forEach(([left, top], index) => {
      const width = 22;
      const height = 49;
      const lower = index >= 2;
      ctx.fillStyle = '#641b1d';
      ctx.fillRect(left, top, width, height);
      const known = Number.isFinite(wear[index]) && Number.isFinite(temperature[index]);
      if (known) {
        const heat = clamp01((temperature[index] - 70) / 50);
        const green = Math.round(76 - heat * 31);
        const length = 34 * (1 - clamp01(wear[index] / 100));
        const outer = lower ? top + height - 1.5 : top + 3.5;
        const inner = lower ? outer - length : outer + length;
        if (length > 0) {
          const fill = ctx.createLinearGradient(left, inner, left, outer);
          fill.addColorStop(0, '#a82922');
          fill.addColorStop(0.23, `rgb(225,${green - 5},34)`);
          fill.addColorStop(1, `rgb(237,${green},39)`);
          ctx.fillStyle = fill;
          ctx.fillRect(left, Math.min(inner, outer), width, length);
        }
      }
      ctx.strokeStyle = '#d3843b';
      ctx.lineWidth = 1.55;
      ctx.strokeRect(left, top, width, height);
      const markerY = top + (lower ? 9 : 42);
      strokePath([[left + 8, markerY], [left + 14, markerY]], known ? '#db8f5e' : '#7b625d', 0.8);
    });
    fillPolygon([[157, 219], [170, 219], [170, 268], [199, 268], [199, 284],
      [170, 284], [170, 333], [157, 333], [157, 284], [133, 284], [133, 268], [157, 268]], TV_COLOR.amber, 3);
    ctx.restore();
    drawArc(x, y, radius, 0, Math.PI * 2, '#b87d2a', 3.8, 18);
    drawArc(x, y, radius, 0, Math.PI * 2, '#deb34e', 2.2, 5);
  }

  function drawResourcePanel(payload) {
    const x = 324;
    const y = 274;
    const radius = 58;
    drawDisc(x, y, radius, '#101614');
    drawSpokes(x, y, 53, [0.16, 0.68, 1.31, 1.72], '#bdc6c1');
    drawArc(x, y, radius, 0, Math.PI * 2, '#449b44', 3.1, 14);
    drawArc(x, y, radius, 0, Math.PI * 2, '#759e50', 1.8, 3);
    const charge = Number.isFinite(payload.car.ers_pct) ? clamp01(state.smoothErs / 100) : null;
    const fuel = Number.isFinite(payload.car.fuel_laps_remaining) ? clamp01(state.smoothFuel / 20) : null;
    const fuelColor = fuel !== null && fuel < 0.1 ? '#ec8246' : '#d8b96e';
    const chargeStart = -Math.PI / 2;
    drawArc(x, y, 51.5, chargeStart, chargeStart + 2 * Math.PI, '#32482c', 0.8);
    drawArc(x, y, 37, Math.PI, Math.PI * 2, '#554931', 0.9);

    if (charge !== null) {
      const angle = chargeStart + Math.PI * 2 * charge;
      if (charge > 0) drawArc(x, y, 51.5, chargeStart, angle, '#91be58', 1.65, 4);
      // Keep the source's outlined three-spoke rotor, driven by live ERS.
      for (const offset of [0, Math.PI * 2 / 3, Math.PI * 4 / 3]) {
        const tip = polar(x, y, 53.5, angle + offset);
        const line = [[x, y], [tip.x, tip.y]];
        strokePath(line, '#809e50', 5.8);
        strokePath(line, '#293a27', 2.4);
      }
    }
    if (fuel !== null) {
      const angle = Math.PI + fuel * Math.PI;
      if (fuel > 0) drawArc(x, y, 37, Math.PI, angle, fuelColor, 1.3, 4);
      const tip = polar(x, y, 37, angle);
      strokePath([[x, y], [tip.x, tip.y]], fuelColor, 1.55, 3);
      drawDisc(tip.x, tip.y, 2.05, fuelColor, 4);
    }
    drawDisc(x, y, 4.2, charge === null ? '#334139' : '#6c9c4c');
    faceText('E', x - 37, y + 10, 5.5, '#e2c98f', '600');
    faceText('F', x + 37, y + 10, 5.5, '#e2c98f', '600');
    faceText('FUEL', x, y + 26, 6.1, fuelColor, '700');
    faceText('ERS', x, y + 43, 6.1, TV_COLOR.trace, '700');
    for (const [lx, ly, valid, color] of [
      [378.5, 225.5, charge !== null, TV_COLOR.green],
      [403, 224.5, fuel !== null, fuel !== null && fuel < 0.1 ? fuelColor : TV_COLOR.green],
    ]) {
      strokePath([[lx, ly + 6], [lx - 4, ly + 19]], '#594c2e', 0.72);
      drawDisc(lx, ly, 6.8, valid ? color : '#36402f', valid ? 5 : 0);
    }
  }

  function drawCenterColumn(payload) {
    const damage = payload.damage.body_damage_pct;
    const powertrain = payload.damage.powertrain_damage_pct;
    const known = Number.isFinite(damage) && Number.isFinite(powertrain);
    const severity = known ? Math.max(damage, powertrain) : 0;
    const lamp = !known ? '#575f5b' : severity >= 55 ? '#ef573e' : severity >= 18 ? '#e6a14b' : '#7bac84';
    phosphorPath([[223, 226], [233, 257], [236, 261], [254, 261], [257, 257], [266, 226]],
      '#eaf4e5', '#b6e4ce', 2.4, 0.31);
    drawDisc(244.5, 232.5, 6.3, lamp, 6);
    drawArc(244.5, 232.5, 7.2, 0, Math.PI * 2, '#d7e2d6', 1.1);
    drawDisc(245, 251.8, 4.8, '#eff4e8', 7);

    const action = payload.strategy.primary_action || 'NONE';
    const signal = { NONE: 'CLEAR', LOW_FUEL: 'FUEL', BRAKE_ZONE: 'BRAKE', SELF_TEST: 'TEST' }[action] || payload.strategy.title;
    phosphorTile(234, 267, 20, 14, `P${payload.session.position}`, '#93bb67', 6.4);
    phosphorTile(234, 283, 21, 13, `L${payload.session.lap_number}`, '#daf2c8', 6.4);
    phosphorTile(234, 298, 22, 12, 'DMG', known && severity < 18 ? '#cde8b8' : lamp, 5.8);
    phosphorTile(233.5, 313, 23, 14, (signal || '—').toUpperCase(), action === 'LOW_FUEL' ? '#eea355' : '#dc5339', 5.7);
  }

  function drawBottomLabels(payload) {
    for (const [x, angle, name, gap] of [[189, -0.065, 'A', payload.gaps.ahead_s], [296, 0.065, 'B', payload.gaps.behind_s]]) {
      ctx.save();
      ctx.translate(x, 345);
      ctx.rotate(angle);
      phosphorTile(-20.5, -6, 41, 12, `${name} ${formatGap(gap)}`, '#7a9147', 5.5);
      ctx.restore();
    }
  }

  function drawSpokes(x, y, radius, angles, color) {
    for (const fraction of angles) {
      const a = polar(x, y, radius * 0.28, Math.PI * fraction);
      const b = polar(x, y, radius, Math.PI * fraction);
      strokePath([[a.x, a.y], [b.x, b.y]], color, 0.88, 2);
    }
  }

  function phosphorTile(x, y, width, height, text, color, size, emission = 0.13) {
    phosphorSpill(x + width / 2, y + height / 2, width * 0.86, color, emission);
    ctx.save();
    ctx.fillStyle = color;
    ctx.shadowColor = hexToRgba(color, emission + 0.35);
    ctx.shadowBlur = 10 * scale;
    roundRect(ctx, x, y, width, height, 1.5, true, false);
    ctx.restore();
    faceText(text, x + width / 2, y + height / 2 + 0.3, size, '#242516', '700', width - 3);
  }

  function faceText(text, x, y, size, color, weight = '500', maxWidth = undefined) {
    ctx.save();
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    ctx.font = `${weight} ${size}px Helvetica Neue`;
    ctx.fillStyle = color;
    if (maxWidth === undefined) ctx.fillText(text, x, y);
    else ctx.fillText(text, x, y, maxWidth);
    ctx.restore();
  }

  function phosphorPath(points, core, glow, width, intensity) {
    // Keep the emitter narrow. A second, translucent pass lights its surroundings.
    strokePath(points, hexToRgba(glow, intensity * 0.28), width + 2.6, 22);
    strokePath(points, hexToRgba(glow, intensity), width + 0.75, 12);
    strokePath(points, core, width, 3);
  }

  function phosphorSpill(x, y, radius, color, opacity) {
    const bloom = ctx.createRadialGradient(x, y, 0, x, y, radius);
    bloom.addColorStop(0, hexToRgba(color, opacity));
    bloom.addColorStop(1, hexToRgba(color, 0));
    ctx.fillStyle = bloom;
    ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
  }

  function fillPolygon(points, fill, blur = 0) {
    ctx.save();
    ctx.fillStyle = fill;
    if (blur && typeof fill === 'string') {
      ctx.shadowColor = fill;
      ctx.shadowBlur = blur * scale;
    }
    ctx.beginPath();
    points.forEach(([x, y], index) => index === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y));
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  function strokePath(points, color, width, blur = 0) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.lineJoin = 'round';
    if (blur) {
      ctx.shadowColor = color;
      ctx.shadowBlur = blur * scale;
    }
    ctx.beginPath();
    points.forEach(([x, y], index) => index === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y));
    ctx.stroke();
    ctx.restore();
  }

  function drawArc(x, y, radius, from, to, color, width, blur = 0) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    if (blur) {
      ctx.shadowColor = color;
      ctx.shadowBlur = blur * scale;
    }
    ctx.beginPath();
    ctx.arc(x, y, radius, from, to);
    ctx.stroke();
    ctx.restore();
  }

  function drawDisc(x, y, radius, color, blur = 0) {
    ctx.save();
    ctx.fillStyle = color;
    if (blur) {
      ctx.shadowColor = color;
      ctx.shadowBlur = blur * scale;
    }
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function fillRingSegment(cx, cy, innerR, outerR, start, end, hex, alpha) {
    ctx.save();
    ctx.fillStyle = hexToRgba(hex, alpha);
    ctx.beginPath();
    const outerStart = polar(cx, cy, outerR, start);
    ctx.moveTo(outerStart.x, outerStart.y);
    ctx.arc(cx, cy, outerR, start, end);
    const innerEnd = polar(cx, cy, innerR, end);
    ctx.lineTo(innerEnd.x, innerEnd.y);
    ctx.arc(cx, cy, innerR, end, start, true);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  function hexToRgba(hex, alpha) {
    const normalized = hex.replace('#', '');
    const value = normalized.length === 3
      ? normalized.split('').map((ch) => ch + ch).join('')
      : normalized;
    const intValue = parseInt(value, 16);
    const r = (intValue >> 16) & 255;
    const g = (intValue >> 8) & 255;
    const b = intValue & 255;
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function roundRect(ctx, x, y, width, height, radius, fill, stroke) {
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + width, y, x + width, y + height, radius);
    ctx.arcTo(x + width, y + height, x, y + height, radius);
    ctx.arcTo(x, y + height, x, y, radius);
    ctx.arcTo(x, y, x + width, y, radius);
    ctx.closePath();
    if (fill) ctx.fill();
    if (stroke) ctx.stroke();
  }

  function polar(cx, cy, r, a) {
    return { x: cx + Math.cos(a) * r, y: cy + Math.sin(a) * r };
  }

  function formatGap(value) {
    return value == null ? '-' : `${value.toFixed(3)}s`;
  }

  function paint(payload, now) {
    const fields = [
      ['smoothSpeed', 'speed_kph', .022, .05, 150],
      ['smoothRpm', 'rpm', .028, .065, 5500],
      ['smoothErs', 'ers_pct', .03, .05, 24],
      ['smoothFuel', 'fuel_laps_remaining', .028, .04, 5],
    ];
    const elapsed = now - previousPaint;
    const fresh = !previousPaint || elapsed > 400;
    previousPaint = now;
    for (const [key, input, baseAlpha, boostAlpha, maxDelta] of fields) {
      const target = Number(payload.car[input]) || 0;
      state[key] = fresh ? target : smoothTowards(state[key], target, baseAlpha, boostAlpha, maxDelta, elapsed / (1000 / 60));
    }
    updatePedalHistory(payload.car, fresh);

    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(scale, scale);
    ctx.translate(-600, -600);
    drawBackground();
    drawReferenceFace(payload);
    ctx.restore();
  }
  return paint;
}
