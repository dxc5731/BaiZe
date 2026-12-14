window.makeSculpture = (THREE, scene, camera, renderer, design) => {
  const backdrop = new THREE.Color(design.colors[2]).lerp(new THREE.Color('#fff7e8'), .68);
  scene.background = backdrop;
  scene.fog = new THREE.Fog(backdrop, 8, 14);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const windowLight = new THREE.DirectionalLight(0xfff0d9, 2.4);
  windowLight.position.set(4, 7, 3);
  windowLight.castShadow = true;
  windowLight.shadow.mapSize.set(1024, 1024);
  windowLight.shadow.normalBias = .015;
  const rim = new THREE.DirectionalLight(0xffb3cd, 1.4);
  rim.position.set(-2, 2, -4);
  scene.add(windowLight, rim, new THREE.HemisphereLight(0xfff8f1, 0xcab1e5, 1.85));
  const solids = {
    ball: new THREE.SphereGeometry(.5, 40, 24), box: new THREE.BoxGeometry(),
    ring: new THREE.TorusGeometry(.41, .09, 18, 60), cylinder: new THREE.CylinderGeometry(.5, .5, 1, 48),
    cone: new THREE.ConeGeometry(.5, 1, 42),
  };
  function solid(geometry, color, size) {
    const mesh = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({color, roughness: .39}));
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.scale.set(...size);
    scene.add(mesh);
    return mesh;
  }
  solid(solids.cylinder, '#fff6e4', [4.4, .24, 4.4]).position.y = -2.12;
  solid(solids.cylinder, design.colors[1], [4.3, .2, 4.3]).position.y = -2.32;
  solid(solids.box, backdrop, [80, .1, 80]).position.y = -2.47;
  const parts = design.objects.map(([shape, color, size, from, to, delay, action]) => {
    const mesh = solid(solids[shape], color, size);
    const start = new THREE.Vector3(...from);
    const end = new THREE.Vector3(...to);
    return progress => {
      const amount = THREE.MathUtils.clamp((progress - delay) / .31, 0, 1);
      const easing = 1 - (1 - amount) ** 3;
      mesh.visible = progress >= delay;
      mesh.position.lerpVectors(start, end, action === 'drop' ? Math.min(1, (amount * 1.6) ** 2) : easing);
      if (action === 'drop' && amount > .625) mesh.position.y += .16 * Math.sin((amount - .625) / .375 * Math.PI);
      if (action === 'spin') mesh.rotation.y = 2 * Math.PI * easing;
      if (action === 'grow') mesh.scale.set(...size).multiplyScalar(easing * (1 + .09 * Math.sin(amount * Math.PI)));
    };
  });
  return progress => {
    parts.forEach(update => update(progress));
    const angle = (progress - .56) * (design.camera === 'orbit' ? .74 : .27);
    const distance = design.camera === 'push' ? 11.5 - 2.5 * progress : 9;
    const height = design.camera === 'rise' ? -.6 + 3.4 * progress : 2.8 - 1.9 * progress;
    camera.position.set(distance * Math.sin(angle), height, distance * Math.cos(angle));
    camera.lookAt(0, -.14, 0);
  };
};
