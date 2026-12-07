// The Asurada web cockpit’s recorded demo scenario.
const lerp = (from, to, t) => from + (to - from) * t;
const clamp01 = value => Math.max(0, Math.min(1, Number.isFinite(value) ? value : 0));

const points = [
  { t: 0, speed: 268, gear: 7, rpm: 11520, ers: 76, fuel: 8.4, drs: true },
  { t: 5, speed: 321, gear: 8, rpm: 12950, ers: 68, fuel: 8.1, drs: true },
  { t: 8, speed: 306, gear: 8, rpm: 12300, ers: 65, fuel: 8.0 },
  { t: 10.5, speed: 112, gear: 3, rpm: 9610, ers: 71, fuel: 7.9 },
  { t: 14, speed: 160, gear: 4, rpm: 11840, ers: 74, fuel: 7.8 },
  { t: 18, speed: 288, gear: 7, rpm: 12980, ers: 64, fuel: 1.1 },
  { t: 21, speed: 246, gear: 6, rpm: 11400, ers: 63, fuel: 0.7 },
  { t: 24, speed: 197, gear: 5, rpm: 10680, ers: 68, fuel: 0.5 },
  { t: 28, speed: 268, gear: 7, rpm: 11520, ers: 76, fuel: 8.4 },
];

function demoGaps(t) {
  return {
    ahead_s: 0.83 + t / 100 + 0.038 * Math.sin(t * 11) + 0.018 * Math.sin(t * 21),
    behind_s: 1.42 - t / 90 + 0.03 * Math.sin(t * 5.8) + 0.019 * Math.sin(t * 17),
  };
}

const pedalPoints = [
  [0, .82, 0], [2.4, .95, 0], [4.2, .99, 0], [5, .96, 0],
  [6.8, .83, 0], [7.3, .39, 0], [8, .06, .27], [8.5, 0, .93],
  [9, .02, .78], [9.8, .03, .52], [10.5, .17, .22], [11.7, .37, 0],
  [14, .72, 0], [17, 1, 0], [18, .43, 0], [19, .19, .07],
  [21, .12, .08], [23, .08, .18], [24, .31, .03], [26, .65, 0], [28, .82, 0],
];

function demoPedals(time) {
  const next = pedalPoints.findIndex(point => point[0] > time);
  const end = next < 0 ? pedalPoints.length - 1 : next;
  const [fromT, fromThrottle, fromBrake] = pedalPoints[Math.max(0, end - 1)];
  const [toT, toThrottle, toBrake] = pedalPoints[end];
  const blend = clamp01((time - fromT) / (toT - fromT));
  return { throttle: lerp(fromThrottle, toThrottle, blend), brake: lerp(fromBrake, toBrake, blend) };
}

export function sampleDemo(t) {
  const nextIndex = points.findIndex((point) => point.t > t);
  const right = points[nextIndex < 0 ? points.length - 1 : nextIndex];
  const left =
    points[Math.max(0, (nextIndex < 0 ? points.length - 1 : nextIndex) - 1)];
  const ratio = (t - left.t) / (right.t - left.t);
  const blend = (name) => lerp(left[name], right[name], ratio);
  const braking = t >= 8 && t < 12;
  const lowFuel = t >= 18 && t < 25;
  return {
    session: {
      track: 'Suzuka Circuit',
      lap_number: 6,
      total_laps: 18,
      position: 4,
      weather: 'Clear',
    },
    car: {
      speed_kph: blend('speed'),
      ...demoPedals(t),
      gear: ratio < 0.6 ? left.gear : right.gear,
      rpm: blend('rpm'),
      ers_pct: blend('ers'),
      fuel_laps_remaining: blend('fuel'),
      drs_open: Boolean(left.drs),
    },
    tyres: {
      wear_pct_corners: [22, 26, 15, 19],
      surface_temperature_c: [93, 98, 89, 91],
    },
    damage: { body_damage_pct: 0, powertrain_damage_pct: 0 },
    gaps: demoGaps(t),
    strategy: lowFuel
      ? {
          primary_action: 'LOW_FUEL',
          title: 'LOW FUEL',
          detail: 'LIFT AND COAST',
          message: '燃油余量下降，提前收油滑行。',
        }
      : braking
        ? {
            primary_action: 'BRAKE_ZONE',
            title: 'BRAKING',
            detail: 'TURN ENTRY',
            message: '进入重刹区，注意前轮负荷。',
          }
        : {
            primary_action: 'NONE',
            title: 'TRACK CLEAR',
            detail: 'RACE MODE',
            message: '当前赛道畅通。',
          },
  };
}
