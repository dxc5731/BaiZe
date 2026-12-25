const fs = require('node:fs');
const path = require('node:path');
const { createCanvas, loadImage } = require('@napi-rs/canvas');
const THREE = require('three');
const { gsap } = require('gsap');
const { interpolate, spring } = require('remotion');

const tau = Math.PI * 2;
const clamp = (value) => Math.max(0, Math.min(1, value));
const glide = gsap.parseEase('sine.inOut');
const sweep = gsap.parseEase('power2.out');
const validPoint = (point) => Array.isArray(point) && point.length === 2 && point.every(Number.isFinite);

function pigment(width, height) {
  const layer = createCanvas(width, height);
  const brush = layer.getContext('2d');
  const grain = brush.createImageData(width, height);
  const random = THREE.MathUtils.seededRandom;
  random(811);
  for (let pos = 0; pos < grain.data.length; pos += 4) {
    const shade = random() > .45 ? 255 : 20;
    grain.data.set([shade, shade, shade, Math.floor(random() * 21)], pos);
  }
  brush.putImageData(grain, 0, 0);
  brush.lineWidth = .65;
  brush.strokeStyle = '#fdf1d461';
  for (let fiber = 0; fiber < 2100; fiber++) {
    const left = random() * width;
    const top = random() * height;
    brush.beginPath();
    brush.moveTo(left, top);
    brush.lineTo(left + random() * 4, top - 2 + random() * 5);
    brush.stroke();
  }
  return layer;
}

function gleam(brush, center, size, color, angle) {
  brush.save();
  brush.translate(center.x, center.y);
  brush.rotate(angle);
  brush.scale(size * .78, size);
  brush.fillStyle = color;
  brush.beginPath();
  brush.moveTo(0, -1);
  brush.bezierCurveTo(.09, -.21, .17, -.07, 1, 0);
  brush.bezierCurveTo(.14, .07, .08, .19, 0, 1);
  brush.bezierCurveTo(-.11, .22, -.15, .06, -1, 0);
  brush.bezierCurveTo(-.21, -.09, -.06, -.17, 0, -1);
  brush.fill();
  brush.restore();
}

function foldedBird(brush, center, angle, size, progress, colors) {
  const wing = .78 + .45 * Math.cos(tau * progress * 3);
  brush.save();
  brush.translate(center.x, center.y);
  brush.rotate(angle);
  brush.scale(size, size);
  const panels = [
    [[-1, -.68 * wing], [.98, 0], [-.24, .1]],
    [[-.24, .1], [.98, 0], [-.39, .51]],
    [[-.39, .51], [.98, 0], [-.04, .24]],
    [[-.75, .82 * wing], [.98, 0], [-.13, .19]],
  ];
  brush.shadowColor = '#30192f63';
  brush.shadowOffsetY = 5 / size;
  brush.shadowBlur = 6;
  panels.forEach((points, index) => {
    brush.beginPath();
    for (const point of points) brush.lineTo(...point);
    brush.closePath();
    brush.fillStyle = ['#fff9dd', colors[1], '#a16a48', colors[0]][index];
    brush.fill();
    brush.shadowColor = 'transparent';
    brush.strokeStyle = '#fff5daac';
    brush.lineWidth = .013;
    brush.stroke();
  });
  brush.restore();
}

function trace(brush, curve, design, progress, colors, frame) {
  const constellation = design.kind === 'constellation';
  const ribbon = design.kind === 'ribbon';
  const head = glide(clamp(progress * 1.17 + .035));
  const tail = constellation ? 0 : Math.max(0, head - .63);
  const line = [];
  const reverse = [];
  const shine = [];
  for (let sample = 0; sample <= 100; sample++) {
    const fraction = sample / 100;
    const position = tail + fraction * (head - tail);
    const current = curve.getPointAt(position);
    const tangent = curve.getTangentAt(position);
    const normal = new THREE.Vector2(-tangent.y, tangent.x);
    const amplitude = Math.sin(Math.PI * fraction) ** .58;
    const tilt = Math.sin(position * 14 - 5 * progress);
    const width = ribbon ? (18 + 6 * Math.sin(position * 9)) * tilt * amplitude : 1.2;
    const drift = ribbon ? 12 * Math.sin(position * 15 + progress * 7) : 0;
    line.push(current.clone().addScaledVector(normal, drift + width));
    reverse.push(current.clone().addScaledVector(normal, drift - width));
    shine.push(current.clone().addScaledVector(normal, drift + width * .63));
  }
  brush.save();
  brush.globalAlpha = Math.min(1, (1 - progress) * 8);
  brush.lineCap = 'round';
  brush.lineJoin = 'round';
  if (ribbon) {
    const satin = brush.createLinearGradient(0, 0, 720, 560);
    for (const [offset, color] of [[0, colors[1]], [.33, colors[0]], [.51, '#fff1bf'], [.65, colors[0]], [1, colors[1]]]) {
      satin.addColorStop(offset, color);
    }
    brush.shadowColor = '#30112663';
    brush.shadowBlur = 14;
    brush.shadowOffsetY = 6;
    brush.fillStyle = satin;
    brush.beginPath();
    for (const point of line.concat(reverse.reverse())) brush.lineTo(point.x, point.y);
    brush.closePath();
    brush.fill();
    brush.shadowColor = 'transparent';
  }
  brush.beginPath();
  for (const point of shine) brush.lineTo(point.x, point.y);
  brush.strokeStyle = ribbon ? '#fff4d0db' : '#fff3cce0';
  brush.lineWidth = ribbon ? 1.2 : 2.4;
  if (!ribbon && !constellation) brush.setLineDash([3, 9]);
  brush.stroke();
  brush.setLineDash([]);
  if (constellation) {
    brush.shadowColor = colors[0];
    brush.shadowBlur = 14;
    for (const control of curve.points) {
      const nearest = shine.findIndex((point) => point.distanceTo(control) < 16);
      if (nearest < 0) continue;
      const pulse = spring({ frame: Math.max(0, frame * (1 - nearest / 101)), fps: 24, config: { damping: 12, stiffness: 170 } });
      gleam(brush, control, (18 + 5 * Math.sin(progress * 10 + nearest)) * pulse, '#fff5bd', .14);
    }
  }
  const current = curve.getPointAt(head);
  const tangent = curve.getTangentAt(head);
  if (ribbon || constellation) {
    gleam(brush, current, 25 + 6 * Math.sin(progress * 25), '#fff8d6', progress * 3);
  } else {
    foldedBird(brush, current, Math.atan2(tangent.y, tangent.x), 33 + 19 * Math.sin(head * Math.PI), progress, colors);
  }
  brush.restore();
}

function turn(brush, sheet, width, height, camera, progress, springValue) {
  const fold = sweep(clamp(progress * 2.68));
  const tilt = (1 - fold) * 1.04 - .047 * Math.sin(progress * tau);
  const widthScale = .88 + .067 * springValue + progress * .07;
  const rotation = new THREE.Euler(0, tilt, .043 * Math.cos(progress * Math.PI));
  const half = width / 2;
  const vertical = height / 2;
  function edge(fraction) {
    const curl = Math.sin(fraction * Math.PI) * 133 * (1 - fold);
    const position = new THREE.Vector3((fraction - .5) * width * widthScale, 0, curl).applyEuler(rotation);
    const upper = position.clone().add(new THREE.Vector3(0, vertical * widthScale, 0).applyEuler(rotation)).project(camera);
    const lower = position.clone().add(new THREE.Vector3(0, -vertical * widthScale, 0).applyEuler(rotation)).project(camera);
    return [new THREE.Vector2((1 + upper.x) * half, (1 - upper.y) * vertical),
            new THREE.Vector2((1 + lower.x) * half, (1 - lower.y) * vertical)];
  }
  const columns = 52;
  const edges = Array.from({ length: columns + 1 }, (_, index) => edge(index / columns));
  brush.save();
  brush.shadowColor = '#25141c99';
  brush.shadowOffsetX = -12;
  brush.shadowOffsetY = 24;
  brush.shadowBlur = 31;
  brush.strokeStyle = '#fff2d1';
  brush.lineWidth = 18;
  brush.fillStyle = '#fff2d1';
  brush.beginPath();
  for (const [upper] of edges) brush.lineTo(upper.x, upper.y);
  for (const [, lower] of [...edges].reverse()) brush.lineTo(lower.x, lower.y);
  brush.closePath();
  brush.fill();
  brush.stroke();
  brush.restore();
  for (let index = 0; index < columns; index++) {
    const [upper, lower] = edges[index];
    const [next] = edges[index + 1];
    const widthStep = width / columns;
    brush.save();
    brush.setTransform((next.x - upper.x) / widthStep, (next.y - upper.y) / widthStep,
      (lower.x - upper.x) / height, (lower.y - upper.y) / height, upper.x, upper.y);
    brush.drawImage(sheet, index * widthStep, 0, widthStep, height, 0, 0, widthStep + 1.45, height);
    brush.fillStyle = `rgba(70,26,18,${(1 - fold) * .27 * Math.sin(index * Math.PI / columns)})`;
    brush.fillRect(0, 0, widthStep + .4, height);
    brush.restore();
  }
}

async function render(job) {
  const { image, frames, width, height, design, output } = job;
  if (width !== 720 || height !== 1280 || !Number.isInteger(frames) || frames < 1 || frames > 720) {
    throw new Error('Expected a 720x1280 job with 1–720 frames');
  }
  const source = await loadImage(fs.readFileSync(image));
  const canvas = createCanvas(width, height);
  const brush = canvas.getContext('2d');
  const focus = validPoint(design.focus) ? design.focus.map(clamp) : [.5, .45];
  const colors = [...(design.colors || []).filter((color) => /^#[a-f\d]{6}$/i.test(color)), '#ffbc72', '#de6864', '#ffeda8'];
  const points = (design.path || []).filter(validPoint).slice(0, 30);
  const knots = points.length > 1 ? points : [[-.1, .72], [.34, .62], [.83, .46], [.6, .28], [.4, .35], [1.15, .18]];
  const curve = new THREE.SplineCurve(knots.map(([left, top]) => new THREE.Vector2(left * width, top * height)));
  const sheet = createCanvas(width, height);
  const paper = sheet.getContext('2d');
  const grain = pigment(width, height);
  const camera = new THREE.PerspectiveCamera(44, width / height, 1, 5000);
  camera.position.z = height / (2 * Math.tan(22 * Math.PI / 180));
  camera.updateMatrixWorld();
  const cover = Math.max(width / source.width, height / source.height);
  const underlay = createCanvas(90, 160);
  underlay.getContext('2d').drawImage(source, 0, 0, 90, 160);
  fs.mkdirSync(output, { recursive: true });
  for (let frame = 0; frame < frames; frame++) {
    const progress = frame / Math.max(1, frames - 1);
    const springValue = spring({ frame, fps: 24, config: { mass: .85, stiffness: 85, damping: 14 } });
    const scale = cover * interpolate(glide(progress), [0, 1], [1.04, 1.23]);
    const span = source.width * scale;
    const rise = source.height * scale;
    const left = Math.max(width - span, Math.min(0, width / 2 - span * focus[0]));
    const top = Math.max(height - rise, Math.min(0, height / 2 - rise * focus[1]));
    paper.drawImage(source, left, top, span, rise);
    if (design.kind === 'flip') {
      brush.drawImage(underlay, -16, -16, width + 32, height + 32);
      brush.fillStyle = '#321d36a8';
      brush.fillRect(0, 0, width, height);
      turn(brush, sheet, width, height, camera, progress, springValue);
    } else {
      brush.drawImage(sheet, 0, 0);
    }
    const wash = brush.createRadialGradient(68, 57, 0, 68, 57, 675);
    wash.addColorStop(0, `${colors[0]}38`);
    wash.addColorStop(1, `${colors[0]}00`);
    brush.fillStyle = wash;
    brush.fillRect(0, 0, width, height);
    const random = THREE.MathUtils.seededRandom;
    random(337);
    for (let index = 0; index < 36; index++) {
      const depth = random();
      const phase = random() * tau;
      const location = new THREE.Vector3((random() - .5) * width + Math.sin(progress * 5 + phase) * 31,
        (random() - .5) * height + progress * 126 * depth, depth * 425).project(camera);
      const center = { x: (1 + location.x) * width / 2, y: (1 - location.y) * height / 2 };
      const pulse = (1 + Math.sin(progress * 11 + phase)) / 2;
      gleam(brush, center, 1 + depth * pulse * 12, '#fff5cacc', phase + progress * .72);
    }
    trace(brush, curve, design, progress, colors, frame);
    brush.drawImage(grain, 0, 0);
    fs.writeFileSync(path.join(output, `${String(frame).padStart(4, '0')}.jpg`), canvas.toBuffer('image/jpeg', 91));
  }
}

render(JSON.parse(fs.readFileSync(process.argv[2], 'utf8').replace(/^\uFEFF/, ''))).catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
