window.makeDessert = (THREE, scene, camera, renderer) => {
  const { sin, cos, PI, pow, exp } = Math;
  const tau = 2 * PI;
  const clamp = value => Math.min(1, Math.max(0, value));
  const ease = value => clamp(value) ** 2 * (3 - 2 * clamp(value));
  let seed = 62572;
  const random = () => ((seed = (1664525 * seed + 1013904223) >>> 0) / 4294967296);
  const put = (parent, mesh, across = 0, height = 0, depth = 0) => {
    mesh.position.set(across, height, depth);
    parent.add(mesh);
    return mesh;
  };
  const material = (color, gloss = 30, specular = 0x504046) =>
    new THREE.MeshPhongMaterial({ color, shininess: gloss, specular });
  const mesh = (parent, geometry, paint, ...position) =>
    put(parent, new THREE.Mesh(geometry, paint), ...position);
  const texture = (width, height, paint) => {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    paint(canvas.getContext('2d'), width, height);
    const map = new THREE.CanvasTexture(canvas);
    map.colorSpace = THREE.SRGBColorSpace;
    return map;
  };
  scene.background = texture(384, 682, (brush, width, height) => {
    const gradient = brush.createLinearGradient(0, 0, 90, height);
    gradient.addColorStop(0, '#f69bbb');
    gradient.addColorStop(.42, '#ffd9d0');
    gradient.addColorStop(.73, '#fff2d8');
    gradient.addColorStop(1, '#ffc2ac');
    brush.fillStyle = gradient;
    brush.fillRect(0, 0, width, height);
    for (let index = 0; index < 29; index++) {
      const left = random() * width;
      const top = random() * height * .75;
      const size = random() * 45 + 5;
      const halo = brush.createRadialGradient(left, top, 0, left, top, size);
      halo.addColorStop(0, '#fffce880');
      halo.addColorStop(.75, '#fffce82b');
      halo.addColorStop(1, '#fffce800');
      brush.fillStyle = halo;
      brush.fillRect(left - size, top - size, size * 2, size * 2);
    }
  });
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  scene.add(new THREE.HemisphereLight(0xfff6f0, 0xffbece, 1.62));
  put(scene, new THREE.DirectionalLight(0xfff3d5, 2.05), -5, 7, 4);
  put(scene, new THREE.DirectionalLight(0xfff8e8, 2.32), 3, 4, -5);
  const pearl = material(0xfff4da, 22, 0x352c20);
  const milk = material(0xfff8e9, 20, 0x302721);
  const berryRed = material(0xec1540, 52, 0x7b382e);
  const mint = material(0x67b34a, 17, 0x413c29);
  const coral = material(0xf98a94, 61);
  const gold = material(0xee9c49, 58, 0xd8ac71);
  const bowl = put(scene, new THREE.Group());
  const lathe = (profile, paint) => mesh(bowl,
    new THREE.LatheGeometry(profile.map(pair => new THREE.Vector2(...pair)), 64), paint);
  const rim = (radius, thickness, height, paint) => {
    const loop = mesh(bowl, new THREE.TorusGeometry(radius, thickness, 9, 64), paint, 0, height);
    loop.rotation.x = PI / 2;
  };
  const shade = texture(128, 128, brush => {
    const gradient = brush.createRadialGradient(64, 64, 0, 64, 64, 64);
    gradient.addColorStop(0, '#972039a8');
    gradient.addColorStop(.4, '#ae475954');
    gradient.addColorStop(1, '#c4577400');
    brush.fillStyle = gradient;
    brush.fillRect(0, 0, 128, 128);
  });
  const shadow = (parent, width, depth, ...position) => {
    const spot = mesh(parent, new THREE.PlaneGeometry(width, depth),
      new THREE.MeshBasicMaterial({ map: shade, transparent: true, depthWrite: false }), ...position);
    spot.rotation.x = -PI / 2;
    return spot;
  };
  shadow(scene, 6.6, 4.6, .28, -1.87, -.12);
  lathe([[0, -1.86], [1.35, -1.86], [1.54, -1.80], [1.62, -1.70], [1.61, -1.63],
    [1.51, -1.60], [1.38, -1.65], [.92, -1.69], [0, -1.69]], material(0xc1e8df, 76));
  rim(1.59, .021, -1.625, gold);
  shadow(bowl, 2.54, 2.38, 0, -1.68, 0);
  lathe([[.01, -1.66], [.87, -1.66], [.92, -1.6], [.968, -1.34], [0, -1.34]], material(0xbb364a));
  lathe([[.965, -1.34], [1.02, -1.05], [1.05, -.94], [0, -.94]], pearl);
  lathe([[1.048, -.94], [1.13, -.49], [1.15, -.42], [0, -.42]], coral);
  lathe([[1.15, -.42], [1.20, -.12], [1.23, .035], [0, .035]], milk);
  const jelly = material(0xe73750, 72);
  lathe([[1.22, .03], [1.243, .092], [1.24, .14], [1.17, .17], [0, .17]], jelly);
  const glass = new THREE.MeshPhongMaterial({ color: 0xffe5eb, transparent: true, opacity: .13,
    depthWrite: false, shininess: 86, specular: 0xffffff });
  lathe([[.01, -1.68], [.91, -1.68], [.955, -1.6], [1.285, .15], [1.28, .21]], glass);
  const highlight = new THREE.MeshPhongMaterial({ color: 0xffffff, transparent: true, opacity: .55,
    depthWrite: false, specular: 0xffffff, shininess: 90 });
  rim(1.266, .042, .17, highlight);
  rim(.922, .036, -1.62, highlight);
  for (const [angle, top, bottom, width] of [[-.84, .065, -1.46, .025], [-.76, .03, -.53, .012], [.96, -.04, -1.11, .018]]) {
    const line = new THREE.CatmullRomCurve3([bottom, (bottom + top) / 2, top].map(height => {
      const radius = 1.26 + height * .19;
      return new THREE.Vector3(radius * sin(angle), height, radius * cos(angle));
    }));
    mesh(bowl, new THREE.TubeGeometry(line, 5, width, 5, false), highlight);
  }
  const sphere = new THREE.SphereGeometry(1, 24, 14);
  mesh(bowl, sphere, milk, 0, .16).scale.set(1.18, .36, 1.18);
  const cream = new THREE.BufferGeometry();
  const vertices = [];
  const faces = [];
  const coils = [];
  for (let step = 0; step <= 152; step++) {
    const ratio = step / 152;
    const angle = ratio * tau * 2.7 - 1.33;
    const distance = .86 * pow(1 - ratio, 1.07);
    const thickness = .353 * (1 - ratio * .4) * (1 - ease((ratio - .85) / .15));
    const center = new THREE.Vector3(distance * cos(angle) + .105 * pow(ratio, 9),
      .27 + 1.12 * ratio + .30 * pow(ratio, 8), distance * sin(angle));
    coils.push({ center, thickness });
    for (let side = 0; side < 24; side++) {
      const arc = side * tau / 24;
      const radius = thickness * (1 + .115 * cos(6 * arc + 5 * ratio));
      vertices.push(center.x + radius * cos(arc) * cos(angle), center.y + radius * sin(arc),
        center.z + radius * cos(arc) * sin(angle));
      if (step) {
        const from = (step - 1) * 24 + side;
        const to = (step - 1) * 24 + (side + 1) % 24;
        faces.push(from, to, from + 24, to, to + 24, from + 24);
      }
    }
  }
  cream.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  cream.setIndex(faces);
  cream.computeVertexNormals();
  mesh(bowl, cream, pearl);
  const fruit = new THREE.SphereGeometry(1, 28, 20);
  const positions = fruit.attributes.position;
  const colors = [];
  for (let index = 0; index < positions.count; index++) {
    const height = positions.getY(index);
    const width = .415 * (1 + height * .33);
    positions.setXYZ(index, positions.getX(index) * width, height * .54, positions.getZ(index) * width);
    colors.push(1, .66 + height * .26, .8 + height * .18);
  }
  fruit.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
  fruit.computeVertexNormals();
  berryRed.vertexColors = true;
  const leaf = new THREE.SphereGeometry(1, 8, 6);
  const seedGeometry = new THREE.SphereGeometry(1, 6, 4);
  const seedPaint = material(0xffd687, 24);
  const stamp = new THREE.Object3D();
  const berries = [[-.68, .77, .51, .89, -.58, .04], [.67, .75, .43, .79, .48, .15],
    [.1, .61, .9, .56, .77, .26], [-.135, 1.62, .05, 1.08, -.22, .34]].map(
    ([across, height, depth, size, tilt, start], index) => {
      const group = put(bowl, new THREE.Group());
      mesh(group, fruit, berryRed);
      const seeds = put(group, new THREE.InstancedMesh(seedGeometry, seedPaint, 52));
      for (let spot = 0; spot < 52; spot++) {
        const latitude = (spot + .5) * 1.77 / 52 - .93;
        const angle = spot * 2.39996;
        const radius = .413 * (1 + latitude * .33) * Math.sqrt(1 - latitude * latitude);
        stamp.position.set(radius * sin(angle), latitude * .54, radius * cos(angle));
        stamp.rotation.set(-latitude * .38, angle, .12, 'YXZ');
        stamp.scale.set(.016, .036, .013);
        stamp.updateMatrix();
        seeds.setMatrixAt(spot, stamp.matrix);
      }
      for (let petal = 0; petal < 7; petal++) {
        const angle = tau * petal / 7;
        const blade = mesh(group, leaf, mint, .17 * sin(angle), .515, .17 * cos(angle));
        blade.scale.set(.095, .037, .196);
        blade.rotation.set(.35 + .18 * sin(petal * 7), angle, 0, 'YXZ');
      }
      const stem = mesh(group, new THREE.CylinderGeometry(.025, .043, .21, 7), mint, .038, .589);
      stem.rotation.z = -.38;
      return progress => {
        const elapsed = (progress - start) / .255;
        const flight = 1 - clamp(elapsed) ** 2;
        const impact = Math.max(0, elapsed - 1);
        const bounce = .29 * Math.abs(sin(impact * 10)) * exp(-impact * 4.4);
        const squash = .16 * exp(-((elapsed - 1) ** 2) * 450);
        group.position.set(across + flight * (index % 2 ? .88 : -.82), height + flight * 6.5 + bounce, depth);
        group.scale.set(size * (1 + squash), size * (1 - squash), size * (1 + squash));
        group.rotation.set(.18 + flight * 3.6, index * 1.25 + flight * 2.56, tilt + flight * 2.52 + bounce * .72);
      };
    });
  const sweets = put(bowl, new THREE.InstancedMesh(new THREE.CapsuleGeometry(.033, .092, 3, 6), material(0xffffff), 110));
  const palette = [0xffca31, 0x4fd5c7, 0xe83078, 0x9360e9, 0xfff9ce, 0xff8331];
  const candy = Array.from({ length: sweets.count }, (_, index) => {
    const angle = random() * tau;
    const distance = index < 74 ? .33 + random() * .74 : 1.37 + random() * 1.18;
    let landing = distance < 1.2 ? .2 : distance < 1.62 ? -1.56 : -1.79;
    for (const { center, thickness } of coils) {
      const rise = thickness ** 2 - (distance * sin(angle) - center.x) ** 2 - (distance * cos(angle) - center.z) ** 2;
      if (rise > 0) landing = Math.max(landing, center.y + Math.sqrt(rise) + .026);
    }
    sweets.setColorAt(index, new THREE.Color(palette[index % palette.length]));
    return { angle, distance, landing, start: random() * .54 + .13, size: .75 + random() * .57 };
  });
  sweets.frustumCulled = false;
  camera.fov = 37;
  camera.aspect = 9 / 16;
  camera.near = .1;
  camera.far = 80;
  camera.updateProjectionMatrix();
  return progress => {
    const phase = clamp(progress);
    const orbit = -.5 + .87 * ease(phase);
    const distance = 9.78 - 1.38 * sin(phase * PI) + .24 * ease(phase);
    camera.position.set(distance * sin(orbit), 4.77 - 2.98 * ease(phase), distance * cos(orbit));
    camera.lookAt(0, .47 - .34 * ease(phase), 0);
    bowl.rotation.y = .16 * sin(tau * phase);
    berries.forEach(update => update(phase));
    candy.forEach(({ angle, distance, landing, start, size }, index) => {
      const elapsed = (phase - start) / .295;
      const impact = Math.max(0, elapsed - 1);
      const flight = 1 - clamp(elapsed) ** 2;
      const bounce = .21 * Math.abs(sin(impact * 14)) * exp(-impact * 6);
      const radius = distance + flight * .42 + bounce * .34;
      const altitude = landing + flight * 8.2 + bounce;
      stamp.position.set(sin(angle) * radius, altitude, cos(angle) * radius);
      stamp.rotation.set(angle + flight * 7, angle * 4, 1.47 + flight * 5 + .31 * sin(angle * 5));
      stamp.scale.setScalar(size);
      stamp.updateMatrix();
      sweets.setMatrixAt(index, stamp.matrix);
    });
    sweets.instanceMatrix.needsUpdate = true;
  };
};
