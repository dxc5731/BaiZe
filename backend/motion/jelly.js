window.makeJelly = (THREE, scene, camera, renderer) => {
  const tau = Math.PI * 2;
  const clamp = (value) => Math.max(0, Math.min(1, value));
  const ease = (value) => clamp(value) ** 2 * (3 - 2 * clamp(value));
  const mix = (start, end, value) => start + (end - start) * value;
  const matte = (color) => new THREE.MeshStandardMaterial({ color, roughness: .72 });
  const place = (geometry, material, left, height, depth, parent = scene) => {
    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(left, height, depth);
    parent.add(mesh);
    return mesh;
  };
  const ball = new THREE.SphereGeometry(1, 24, 16);
  function oval(parent, material, left, height, depth, width, rise, length) {
    const mesh = place(ball, material, left, height, depth, parent);
    mesh.scale.set(width, rise, length);
    return mesh;
  }
  function slab(parent, size, material, left, height, depth, radius) {
    const [width, rise, length] = size;
    const shape = new THREE.Shape();
    const half = width / 2;
    const reach = length / 2;
    shape.moveTo(-half + radius, -reach);
    shape.lineTo(half - radius, -reach);
    shape.quadraticCurveTo(half, -reach, half, -reach + radius);
    shape.lineTo(half, reach - radius);
    shape.quadraticCurveTo(half, reach, half - radius, reach);
    shape.lineTo(-half + radius, reach);
    shape.quadraticCurveTo(-half, reach, -half, reach - radius);
    shape.lineTo(-half, -reach + radius);
    shape.quadraticCurveTo(-half, -reach, -half + radius, -reach);
    const bevel = Math.min(.026, rise * .24, radius * .33);
    const geometry = new THREE.ExtrudeGeometry(shape, { depth: rise - bevel * 2, bevelThickness: bevel,
      bevelSize: bevel, bevelSegments: 3, curveSegments: 5 });
    geometry.rotateX(-Math.PI / 2);
    return place(geometry, material, left, height + bevel, depth, parent);
  }
  function painted(size, paint) {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = size;
    paint(canvas.getContext('2d'), size);
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    return texture;
  }
  const feather = painted(256, (brush) => {
    const fade = brush.createRadialGradient(128, 128, 0, 128, 128, 128);
    fade.addColorStop(0, '#ffffff');
    fade.addColorStop(.45, '#ffffffc0');
    fade.addColorStop(1, '#ffffff00');
    brush.fillStyle = fade;
    brush.fillRect(0, 0, 256, 256);
  });
  function shade(parent, width, length, left, height, depth, color, opacity) {
    const material = new THREE.MeshBasicMaterial({ map: feather, color, transparent: true, opacity, depthWrite: false });
    const shadow = place(new THREE.PlaneGeometry(width, length), material, left, height, depth, parent);
    shadow.rotation.x = -Math.PI / 2;
    return shadow;
  }
  scene.background = new THREE.Color('#ffe4d6');
  camera.fov = 35;
  camera.aspect = 9 / 16;
  camera.near = .08;
  camera.far = 75;
  camera.updateProjectionMatrix();
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.NoToneMapping;
  scene.add(new THREE.HemisphereLight(0xfff8f4, 0xffc7c3, 1.65));
  const light = new THREE.DirectionalLight(0xffefe1, 2.05);
  light.position.set(-4, 7, 3);
  scene.add(light);
  const rim = new THREE.DirectionalLight(0xd7edff, .86);
  rim.position.set(2, 4, -4);
  scene.add(rim);

  const desk = painted(1024, (brush, size) => {
    const paper = brush.createLinearGradient(0, 0, size, size);
    paper.addColorStop(0, '#ffecdc');
    paper.addColorStop(1, '#e7c4b5');
    brush.fillStyle = paper;
    brush.fillRect(0, 0, size, size);
    for (let index = 0; index < 90; index++) {
      brush.fillStyle = index % 2 ? '#ad6f4a08' : '#ffffff0a';
      brush.fillRect(0, index * 11.8, size, 1 + 2 * Math.sin(index * 5));
    }
    brush.translate(512, 512);
    brush.rotate(-.51);
    for (let index = -3; index < 4; index++) {
      const offset = index * 167;
      const stripe = brush.createLinearGradient(offset, 0, offset + 158, 0);
      stripe.addColorStop(0, '#916f9700');
      stripe.addColorStop(.2, '#916f9726');
      stripe.addColorStop(.78, '#916f9726');
      stripe.addColorStop(1, '#916f9700');
      brush.fillStyle = stripe;
      brush.fillRect(offset, -900, 158, 1800);
    }
  });
  const deskMesh = place(new THREE.PlaneGeometry(27, 27), new THREE.MeshBasicMaterial({ map: desk }), 0, 0, 0);
  deskMesh.rotation.x = -Math.PI / 2;
  const cocoa = matte('#653949');
  const porcelain = matte('#fff0e5');
  const rose = matte('#fa94ad');
  const peach = matte('#f0bbb5');
  const gold = matte('#ffb745');
  const mint = matte('#73c1b2');
  const keyboard = new THREE.Group();
  keyboard.position.set(.05, 0, -3.02);
  keyboard.rotation.y = -.17;
  scene.add(keyboard);
  shade(keyboard, 10, 3.4, .15, .006, .17, '#753951', .41);
  slab(keyboard, [7.8, .21, 2.19], matte('#d68f94'), 0, .02, 0, .24);
  slab(keyboard, [7.72, .12, 2.1], peach, 0, .22, 0, .23);
  for (let row = 0; row < 4; row++) {
    for (let col = -7; col <= 7; col++) {
      if (row === 3 && Math.abs(col) <= 2 && col !== 0) continue;
      const space = row === 3 && col === 0;
      const left = .49 * col + (row % 2 && !space ? .045 : 0);
      const depth = -.73 + row * .49;
      slab(keyboard, [space ? 2.39 : .407, .127, .386], space || col === 4 ? rose : porcelain,
        left, .338, depth, .073);
      if (!space) oval(keyboard, peach, left, .467, depth, .047, .006, .031);
    }
  }
  const journal = new THREE.Group();
  journal.position.set(-1.99, .016, 2.03);
  journal.rotation.y = -.33;
  scene.add(journal);
  shade(journal, 4, 4.2, .06, .002, .07, '#743953', .34);
  slab(journal, [2.69, .085, 3.37], mint, 0, 0, 0, .11);
  slab(journal, [2.58, .09, 3.29], porcelain, 0, .085, 0, .09);
  const paper = painted(512, (brush, size) => {
    brush.fillStyle = '#fff5df';
    brush.fillRect(0, 0, size, size);
    brush.fillStyle = '#b7c8bd';
    for (let col = 0; col < size; col += 32) brush.fillRect(col, 0, 1.1, size);
    for (let row = 0; row < size; row += 25) brush.fillRect(0, row, size, 1.1);
    brush.lineWidth = 5;
    brush.strokeStyle = '#e88587';
    brush.lineCap = 'round';
    for (let index = 0; index < 3; index++) {
      brush.beginPath();
      for (let step = 0; step < 220; step++) {
        brush.lineTo(255 + step, 215 + index * 53 + Math.sin(step * .18) * 6 + Math.sin(step * .06) * 4);
      }
      brush.stroke();
    }
  });
  const page = place(new THREE.PlaneGeometry(2.51, 3.2), new THREE.MeshBasicMaterial({ map: paper }), 0, .18, 0, journal);
  page.rotation.x = -Math.PI / 2;
  for (let index = 0; index < 10; index++) {
    const loop = place(new THREE.TorusGeometry(.12, .018, 8, 20), gold, -1.25, .17, -1.35 + index * .3, journal);
    loop.rotation.z = .15;
  }
  const pencil = new THREE.Group();
  pencil.position.set(1.63, .11, 1.58);
  pencil.rotation.y = -.48;
  scene.add(pencil);
  shade(pencil, .47, 3.65, .05, -.092, .03, '#844e5c', .43);
  for (const [radius, endRadius, length, depth, material] of [
    [.095, .095, 2.31, 0, gold], [.023, .095, .31, -1.31, porcelain],
    [0, .029, .1, -1.51, cocoa], [.1, .1, .16, 1.18, mint], [.095, .095, .2, 1.36, rose],
  ]) {
    const part = place(new THREE.CylinderGeometry(radius, endRadius, length, 12), material, 0, 0, depth, pencil);
    part.rotation.x = -Math.PI / 2;
  }

  const contact = shade(scene, 3.5, 2.85, .18, .017, .18, '#8a224d', .57);
  const glow = shade(scene, 2.93, 2.38, -.03, .022, .07, '#ff4285', .56);
  const body = new THREE.Group();
  scene.add(body);
  const geometry = new THREE.BoxGeometry(2, 2, 2, 46, 36, 46);
  const positions = geometry.attributes.position;
  const rest = new Float32Array(positions.array.length);
  const corner = .49;
  const anchor = new THREE.Vector3();
  const surface = new THREE.Vector3();
  for (let index = 0; index < positions.count; index++) {
    surface.fromBufferAttribute(positions, index);
    anchor.copy(surface).clampScalar(-1 + corner, 1 - corner);
    surface.sub(anchor).normalize().multiplyScalar(corner).add(anchor);
    surface.toArray(rest, index * 3);
  }
  const material = new THREE.ShaderMaterial({
    vertexShader: `
      varying vec3 vPoint;
      varying vec3 vNormalView;
      varying vec3 vEye;
      void main(){
        vPoint = position;
        vNormalView = normalize(normalMatrix * normal);
        vec4 eye = modelViewMatrix * vec4(position, 1.0);
        vEye = -eye.xyz;
        gl_Position = projectionMatrix * eye;
      }`,
    fragmentShader: `
      varying vec3 vPoint;
      varying vec3 vNormalView;
      varying vec3 vEye;
      float panel(vec2 delta, vec2 extent, float blur){
        vec2 edge = abs(delta)-extent;
        return 1.0-smoothstep(0.,blur,length(max(edge,0.)));
      }
      void main(){
        vec3 normalV = normalize(vNormalView);
        vec3 eye = normalize(vEye);
        vec3 reflection = reflect(-eye,normalV);
        float fresnel = pow(1.0-clamp(dot(normalV,eye),0.,1.),2.0);
        float height = clamp(vPoint.y/1.67,0.,1.);
        float sun = max(0.,dot(normalV,normalize(vec3(-.5,.85,.45))));
        vec3 gel = mix(vec3(.76,.012,.114),vec3(1.,.095,.28),height);
        gel = mix(gel,vec3(1.,.39,.53),.34*sun+.21*height);
        float pool = exp(-pow(abs(height-.14)*6.,2.));
        gel += pool*vec3(.26,.086,.13);
        gel += fresnel*vec3(.54,.39,.39);
        gel += .10*max(0.,reflection.y);
        vec2 window = mat2(.96,.28,-.28,.96)*reflection.xy;
        float light = panel(window-vec2(-.46,.48),vec2(.19,.038),.032);
        light += .64*panel(window-vec2(-.46,.365),vec2(.19,.012),.03);
        light += .6*panel(window-vec2(.76,.03),vec2(.025,.24),.06);
        light += .85*pow(max(0.,dot(reflection,normalize(vec3(-.55,.8,.52)))),36.);
        gel = mix(gel,vec3(1.,.965,.92),clamp(light,0.,1.));
        gl_FragColor=vec4(gel,1.);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`,
  });
  const jelly = place(geometry, material, 0, 0, 0, body);
  jelly.frustumCulled = false;
  const cream = new THREE.MeshBasicMaterial({ color: '#fff9df' });
  const eyes = [];
  const face = new THREE.Group();
  body.add(face);
  for (const side of [-1, 1]) {
    const eye = oval(face, cocoa, side * .315, 0, 0, .054, .076, .027);
    oval(eye, cream, -.23, .36, .92, .27, .21, .16);
    eyes.push(eye);
    oval(face, new THREE.MeshBasicMaterial({ color: '#ffadc1' }), side * .455, -.103, .001, .106, .043, .02);
  }
  const smile = new THREE.QuadraticBezierCurve3(new THREE.Vector3(-.093, -.025, .01),
    new THREE.Vector3(0, -.145, .01), new THREE.Vector3(.093, -.025, .01));
  place(new THREE.TubeGeometry(smile, 16, .014, 7, false), cocoa, 0, 0, 0, face);
  const paw = new THREE.Group();
  scene.add(paw);
  const fur = matte('#fff4df');
  oval(paw, fur, 0, .38, 0, .36, .38, .34);
  const foreleg = place(new THREE.CylinderGeometry(.415, .285, 5.3, 32), fur, 1.35, 2.84, -.59, paw);
  foreleg.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), new THREE.Vector3(.48, .88, -.21).normalize());
  for (let index = -1; index <= 1; index++) {
    oval(paw, fur, index * .182, .15 + .043 * Math.abs(index), .125, .143, .158, .182);
    oval(paw, rose, index * .182, .134 + .043 * Math.abs(index), .289, .065, .068, .025);
  }
  oval(paw, rose, 0, .382, .32, .146, .104, .023);
  const cuff = place(new THREE.TorusGeometry(.302, .065, 12, 30), mint, .22, .774, -.11, paw);
  cuff.rotation.set(Math.PI / 2, .48, .06);
  oval(paw, gold, .24, .73, .234, .096, .104, .096);
  const sparks = [];
  for (let index = 0; index < 12; index++) {
    const shape = new THREE.Shape();
    shape.moveTo(0, 1);
    shape.quadraticCurveTo(.06, .08, .73, 0);
    shape.quadraticCurveTo(.06, -.08, 0, -1);
    shape.quadraticCurveTo(-.06, -.08, -.73, 0);
    shape.quadraticCurveTo(-.06, .08, 0, 1);
    sparks.push(place(new THREE.ShapeGeometry(shape), index % 3 ? cream : gold, 0, 0, 0));
  }
  const taps = [[.085, .235, .31, .386], [.467, .599, .69, .775]];
  return (progress) => {
    const time = clamp(progress);
    const second = ease((time - .391) / .08);
    const target = mix(.18, -.235, second);
    let press = 0;
    let rebound = 0;
    let burst = -1;
    for (const [start, down, hold, release] of taps) {
      press += ease((time - start) / (down - start)) - ease((time - hold) / (release - hold));
      const elapsed = time - release;
      if (elapsed >= 0) {
        rebound += Math.exp(-elapsed * 18) * Math.sin(elapsed * 71);
        burst = elapsed / .21;
      }
    }
    const approach = ease(time / .105) * (1 - ease((time - .755) / .155));
    const lift = 1 - approach + .24 * (1 - press) * Math.sin(Math.PI * second);
    const squish = 1 + press * .135 - rebound * .078;
    const stretch = 1 - press * .145 + rebound * .155;
    const depression = press * .692 - rebound * .13;
    for (let index = 0; index < positions.count; index++) {
      const left = rest[index * 3];
      const level = rest[index * 3 + 1];
      const depth = rest[index * 3 + 2];
      const distance = (left - target) ** 2 + (depth - .011) ** 2;
      const surfaceWeight = ease((level + .15) / 1.11);
      const dimple = Math.exp(-distance * 4.7) * depression * surfaceWeight;
      const ridge = Math.exp(-((Math.sqrt(distance) - .61) ** 2) * 26) * .115 * press * surfaceWeight;
      const bulge = 1 + .054 * (1 - level ** 2) * press;
      positions.setXYZ(index, left * 1.12 * bulge * squish, .846 * (1 + level) * stretch - dimple + ridge,
        depth * 1.028 * squish * bulge);
    }
    positions.needsUpdate = true;
    geometry.computeVertexNormals();
    body.rotation.y = -.13 + .09 * Math.sin(time * tau);
    face.position.set(0, .86 * stretch, 1.028 * squish * (1 + .054 * press));
    face.scale.set(squish, stretch, 1);
    for (const eye of eyes) eye.scale.y = .076 * (1 - .86 * ease((press - .57) / .35));
    paw.position.set(target * 1.12 * squish + lift * 1.62, 1.692 * stretch - depression + lift * 2.53 + .09 * (1 - press), .06);
    paw.rotation.z = -.054 + .08 * Math.sin(time * tau);
    contact.scale.setScalar(squish);
    glow.scale.setScalar(squish);
    glow.material.opacity = .5 + .19 * press;
    const angle = .26 - .57 * time;
    const distance = 7.72 - .55 * Math.sin(time * Math.PI) - .21 * press;
    camera.position.set(distance * Math.sin(angle), 5.63 + 1.21 * press + .31 * Math.sin(time * tau), distance * Math.cos(angle));
    camera.lookAt(0, .74 + .09 * press, 0);
    camera.updateMatrixWorld();
    sparks.forEach((spark, index) => {
      const fraction = clamp(burst - (index % 3) * .045);
      const phase = index * 2.4;
      const radius = .45 + 1.42 * Math.sqrt(fraction);
      spark.position.set(radius * Math.cos(phase), 1.4 + Math.sin(phase) * radius * .65 + .55 * fraction, .45 + .45 * Math.sin(index));
      spark.quaternion.copy(camera.quaternion);
      spark.rotateZ(phase + fraction);
      spark.scale.setScalar(.169 * Math.sin(fraction * Math.PI) * (index % 3 === 1 ? .66 : 1));
    });
  };
};
