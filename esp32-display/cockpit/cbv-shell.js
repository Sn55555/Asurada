// Geometry and controls from the project's web cockpit CB·V.
export const cbvCenter = [103, 94];
const fullTurn = Math.PI * 2;

function gradient(ctx, x, y, x2, y2, stops) {
  const paint = ctx.createLinearGradient(x, y, x2, y2);
  for (const [position, color] of stops) paint.addColorStop(position, color);
  return paint;
}

function disc(ctx, x, y, radius, fill, stroke, width = 1) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, fullTurn);
  if (fill) {
    ctx.fillStyle = fill;
    ctx.fill();
  }
  if (stroke) {
    ctx.lineWidth = width;
    ctx.strokeStyle = stroke;
    ctx.stroke();
  }
}

export function paintCBVShell(canvas, originX, originY, scale) {
  const metal = canvas.getContext('2d');
  metal.translate(originX, originY);
  metal.scale(scale, scale);
  metal.translate(-cbvCenter[0], -cbvCenter[1]);
  const center = cbvCenter;

  const body = new Path2D('M24 11 H81 Q89 11 96 20 H105 C146 20 178 51 178 92 C178 134 146 163 104 163 C67 163 37 138 32 101 L18 95 Q13 93 13 85 V27 Q13 13 24 11 Z');
  metal.lineJoin = 'round';
  metal.fillStyle = '#080d0e';
  metal.save();
  metal.translate(1, 4);
  metal.fill(body);
  metal.restore();
  metal.fillStyle = gradient(metal, 30, 10, 160, 158, [[0, '#f1f0df'], [.42, '#d9e4d8'], [.76, '#aabcb2'], [1, '#eef0dc']]);
  metal.fill(body);
  metal.lineWidth = 2.2;
  metal.strokeStyle = '#303c3c';
  metal.stroke(body);

  const bezel = gradient(metal, 68, 24, 135, 151, [[0, '#a7c2bc'], [.28, '#dbe6d7'], [.55, '#607e77'], [.83, '#cdd9ce'], [1, '#abc5b9']]);
  disc(metal, ...center, 66.5, bezel, '#4e5e5a', 1.4);
  for (const angle of [-1.21, -.25, .58, 1.98, 2.62]) {
    metal.beginPath();
    metal.arc(...center, 64.6, angle - .055, angle + .055);
    metal.strokeStyle = '#172322';
    metal.lineWidth = 4.3;
    metal.stroke();
  }
  disc(metal, ...center, 61.5, '#000', '#18282a', 2.4);
  disc(metal, ...center, 59.3, null, '#a1c3ca52');
  metal.fillStyle = '#283d46';
  metal.font = '900 17px Arial, sans-serif';
  metal.fillText('CB·V', 53, 29);

  disc(metal, 36, 40, 11.2, '#667b72', '#485753');
  disc(metal, 36, 40, 8.1, '#081013', '#222e2c');
  disc(metal, 35, 39, 3.3, '#c9dbd0', '#a5b9ae');
  disc(metal, 34, 64, 5.9, '#213330', '#74867e');
  disc(metal, 34, 64, 2.6, '#d8ddc9');

  const warning = new Path2D('M179 69 H207 L192 91 Z');
  metal.fillStyle = '#ddbf5f';
  metal.fill(warning);
  metal.fillStyle = '#ac5140';
  metal.fill(new Path2D('M195 61 L203 65 L194 77 L199 80 L190 86 L186 76 L191 77 Z'));

  disc(metal, 189, 126, 23, '#313c3a', '#060b0c', 2);
  disc(metal, 189, 125, 19.5, bezel, '#a1b0a2');
  disc(metal, 189, 125, 15, '#101a17', '#41534d', 1.4);
  disc(metal, 189, 125, 11, gradient(metal, 181, 115, 196, 135, [[0, '#93c452'], [.5, '#598b41'], [1, '#294e29']]), '#709561');
  metal.beginPath();
  metal.moveTo(184, 132);
  metal.lineTo(194, 118);
  metal.strokeStyle = '#d5e4b9b0';
  metal.lineWidth = 2;
  metal.stroke();
}
