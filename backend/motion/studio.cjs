const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright-core');
const {gsap} = require('gsap');

async function render(kind, output, frames, design) {
  if (!['jelly', 'dessert', 'sculpture'].includes(kind) || !(frames >= 2 && frames <= 144)) throw Error('Invalid shot');
  const browser = await chromium.launch({channel: 'chrome', headless: true,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--disable-background-networking']});
  try {
    const page = await browser.newPage({viewport: {width: 720, height: 1280}});
    await page.route('**/*', route => route.abort());
    await page.addScriptTag({content: 'window.exports = {};\n' + fs.readFileSync(require.resolve('three'), 'utf8')});
    await page.addScriptTag({path: path.join(__dirname, `${kind}.js`)});
    await page.evaluate(({type, design}) => {
      const THREE = window.exports;
      const renderer = new THREE.WebGLRenderer({antialias: true, preserveDrawingBuffer: true});
      renderer.setSize(720, 1280);
      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(42, 9 / 16, .01, 100);
      const update = ({jelly: window.makeJelly, dessert: window.makeDessert, sculpture: window.makeSculpture})[type](THREE, scene, camera, renderer, design);
      window.frameAt = progress => {
        update(progress);
        renderer.render(scene, camera);
        return renderer.domElement.toDataURL('image/jpeg', .94).split(',')[1];
      };
    }, {type: kind, design});
    fs.mkdirSync(output, {recursive: true});
    const clock = {value: 0};
    const timeline = gsap.timeline({paused: true}).to(clock, {value: .34, duration: .31, ease: 'sine.inOut'})
      .to(clock, {value: .8, duration: .47, ease: 'none'}).to(clock, {value: 1, duration: .22, ease: 'sine.out'});
    for (let frame = 0; frame < frames; frame++) {
      timeline.progress(frame / (frames - 1));
      const encoded = await page.evaluate(progress => window.frameAt(progress), clock.value);
      fs.writeFileSync(path.join(output, `${String(frame).padStart(4, '0')}.jpg`), Buffer.from(encoded, 'base64'));
    }
  } finally {
    await browser.close();
  }
}

const {design, output, frames} = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
render(design.stage, output, frames, design).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
