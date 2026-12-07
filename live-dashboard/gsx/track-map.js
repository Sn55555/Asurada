// Keep each continuous run separate when a position or a stretch of time is missing.
function trackRuns(points) {
  const runs = [];
  let run;
  for (const point of points) {
    if (!Number.isFinite(point[6]) || !Number.isFinite(point[7])) {
      run = null;
      continue;
    }
    if (!run || point[0] - run.at(-1)[0] > 2) {
      run = [];
      runs.push(run);
    }
    run.push(point);
  }
  return runs.filter(samples => samples.length >= 2);
}

function trackProjection(runs, width, height, padding) {
  let left = Infinity, right = -Infinity, near = Infinity, far = -Infinity;
  for (const run of runs) {
    for (const point of run) {
      left = Math.min(left, point[6]);
      right = Math.max(right, point[6]);
      near = Math.min(near, point[7]);
      far = Math.max(far, point[7]);
    }
  }
  const scale = Math.min((width - padding * 2) / Math.max(1, right - left),
    (height - padding * 2) / Math.max(1, far - near));
  return runs.map(run => run.map(point => ({
    x: width / 2 + (point[6] - (right + left) / 2) * scale,
    y: height / 2 - (point[7] - (far + near) / 2) * scale,
    time: point[0],
  })));
}

function trackLine(points) {
  return points.map(({x, y}, i) => (i ? 'L' : 'M') + x.toFixed(2) + ' ' + y.toFixed(2)).join(' ');
}
