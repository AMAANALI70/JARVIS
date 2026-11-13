// The core: a noise-displaced energy sphere with a fresnel rim, a particle shell and two orbit rings.
// Driven by window.JarvisOrb.setState(name) and .setLevel(0..1) (voice amplitude).
import * as THREE from "https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js";

const host = document.getElementById("orb");
const canvas = document.getElementById("orb-canvas");

const STATES = {
  //            colour      speed  amp   ring speed
  // monochrome: silver at rest, pure white when active; only "needs approval" carries colour (iOS orange)
  idle:        ["#c7ccd4", 0.16, 0.07, 0.10],
  thinking:    ["#ffffff", 0.70, 0.13, 0.55],
  working:     ["#ffffff", 0.50, 0.12, 0.40],
  approval:    ["#ff9f0a", 0.22, 0.08, 0.08],
  listening:   ["#ffffff", 0.35, 0.08, 0.25],
  transcribing:["#e9ebef", 0.65, 0.11, 0.50],
  speaking:    ["#ffffff", 0.30, 0.08, 0.20],
};

const NOISE = /* glsl */ `
vec3 mod289(vec3 x){return x-floor(x*(1.0/289.0))*289.0;}
vec4 mod289(vec4 x){return x-floor(x*(1.0/289.0))*289.0;}
vec4 permute(vec4 x){return mod289(((x*34.0)+1.0)*x);}
vec4 taylorInvSqrt(vec4 r){return 1.79284291400159-0.85373472095314*r;}
float snoise(vec3 v){
  const vec2 C=vec2(1.0/6.0,1.0/3.0); const vec4 D=vec4(0.0,0.5,1.0,2.0);
  vec3 i=floor(v+dot(v,C.yyy)); vec3 x0=v-i+dot(i,C.xxx);
  vec3 g=step(x0.yzx,x0.xyz); vec3 l=1.0-g; vec3 i1=min(g.xyz,l.zxy); vec3 i2=max(g.xyz,l.zxy);
  vec3 x1=x0-i1+C.xxx; vec3 x2=x0-i2+C.yyy; vec3 x3=x0-D.yyy; i=mod289(i);
  vec4 p=permute(permute(permute(i.z+vec4(0.0,i1.z,i2.z,1.0))+i.y+vec4(0.0,i1.y,i2.y,1.0))+i.x+vec4(0.0,i1.x,i2.x,1.0));
  float n_=0.142857142857; vec3 ns=n_*D.wyz-D.xzx; vec4 j=p-49.0*floor(p*ns.z*ns.z);
  vec4 x_=floor(j*ns.z); vec4 y_=floor(j-7.0*x_); vec4 x=x_*ns.x+ns.yyyy; vec4 y=y_*ns.x+ns.yyyy; vec4 h=1.0-abs(x)-abs(y);
  vec4 b0=vec4(x.xy,y.xy); vec4 b1=vec4(x.zw,y.zw); vec4 s0=floor(b0)*2.0+1.0; vec4 s1=floor(b1)*2.0+1.0; vec4 sh=-step(h,vec4(0.0));
  vec4 a0=b0.xzyw+s0.xzyw*sh.xxyy; vec4 a1=b1.xzyw+s1.xzyw*sh.zzww;
  vec3 p0=vec3(a0.xy,h.x); vec3 p1=vec3(a0.zw,h.y); vec3 p2=vec3(a1.xy,h.z); vec3 p3=vec3(a1.zw,h.w);
  vec4 norm=taylorInvSqrt(vec4(dot(p0,p0),dot(p1,p1),dot(p2,p2),dot(p3,p3))); p0*=norm.x; p1*=norm.y; p2*=norm.z; p3*=norm.w;
  vec4 m=max(0.6-vec4(dot(x0,x0),dot(x1,x1),dot(x2,x2),dot(x3,x3)),0.0); m=m*m;
  return 42.0*dot(m*m,vec4(dot(p0,x0),dot(p1,x1),dot(p2,x2),dot(p3,x3)));
}`;

function init() {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 50);
  camera.position.set(0, 0, 6.2);

  const u = {
    uTime: { value: 0 },
    uSpeed: { value: STATES.idle[1] },
    uAmp: { value: STATES.idle[2] },
    uLevel: { value: 0 },
    uColor: { value: new THREE.Color(STATES.idle[0]) },
  };

  // --- core sphere
  const core = new THREE.Mesh(
    new THREE.IcosahedronGeometry(1, 48),
    new THREE.ShaderMaterial({
      uniforms: u,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      vertexShader: NOISE + /* glsl */ `
        uniform float uTime, uSpeed, uAmp, uLevel;
        varying vec3 vNormal; varying vec3 vView; varying float vN;
        void main(){
          float t = uTime * uSpeed;
          float n = snoise(normal * 1.3 + t) * 0.78 + snoise(normal * 2.6 - t * 1.3) * 0.22;
          float d = n * (uAmp + uLevel * 0.10) + uLevel * 0.06;  // voice swells the core, it doesn't crumple it
          vec3 p = position + normal * d;
          vN = n;
          vec4 mv = modelViewMatrix * vec4(p, 1.0);
          vNormal = normalize(normalMatrix * normal);
          vView = normalize(-mv.xyz);
          gl_Position = projectionMatrix * mv;
        }`,
      fragmentShader: /* glsl */ `
        uniform vec3 uColor; uniform float uLevel;
        varying vec3 vNormal; varying vec3 vView; varying float vN;
        void main(){
          float fres = pow(1.0 - max(dot(vNormal, vView), 0.0), 2.6);
          float core = 0.10 + 0.10 * vN;
          vec3 c = uColor * (fres * (1.15 + uLevel * 1.2) + core);
          c += vec3(1.0) * pow(fres, 6.0) * 0.35;
          gl_FragColor = vec4(c, clamp(fres + core, 0.0, 1.0));
        }`,
    })
  );
  const rig = new THREE.Group(); scene.add(rig); // everything tilts together toward the cursor
  rig.add(core);

  // --- inner glow billboard
  const glowTex = (() => {
    const c = document.createElement("canvas"); c.width = c.height = 128;
    const g = c.getContext("2d"); const grd = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    grd.addColorStop(0, "rgba(255,255,255,0.9)"); grd.addColorStop(0.25, "rgba(255,255,255,0.25)"); grd.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = grd; g.fillRect(0, 0, 128, 128);
    return new THREE.CanvasTexture(c);
  })();
  const glow = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, color: u.uColor.value, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, opacity: 0.55 }));
  glow.material.color = u.uColor.value;
  glow.scale.setScalar(2.2);
  rig.add(glow);

  // --- particle shell (Fibonacci sphere)
  const N = 1800, pos = new Float32Array(N * 3), seed = new Float32Array(N);
  for (let i = 0; i < N; i++) {
    const y = 1 - (i / (N - 1)) * 2, r = Math.sqrt(1 - y * y), th = i * 2.399963229728653;
    const R = 1.42 + (Math.random() - 0.5) * 0.08;
    pos.set([Math.cos(th) * r * R, y * R, Math.sin(th) * r * R], i * 3);
    seed[i] = Math.random();
  }
  const pg = new THREE.BufferGeometry();
  pg.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  pg.setAttribute("seed", new THREE.BufferAttribute(seed, 1));
  const shell = new THREE.Points(pg, new THREE.ShaderMaterial({
    uniforms: u, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    vertexShader: NOISE + /* glsl */ `
      uniform float uTime, uSpeed, uLevel; attribute float seed; varying float vA;
      void main(){
        vec3 p = position;
        float n = snoise(normalize(p) * 2.0 + uTime * uSpeed * 0.6);
        p *= 1.0 + n * 0.05 + uLevel * 0.12 * seed;
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        vA = 0.25 + 0.75 * smoothstep(-0.2, 0.8, n) * (0.5 + seed * 0.5);
        gl_PointSize = (1.6 + seed * 1.6) * (6.0 / -mv.z);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: /* glsl */ `
      uniform vec3 uColor; varying float vA;
      void main(){ float d = length(gl_PointCoord - 0.5); if (d > 0.5) discard; gl_FragColor = vec4(uColor, vA * (1.0 - d * 2.0) * 0.7); }`,
  }));
  rig.add(shell);

  // --- orbit rings
  const ring = (radius, tilt, dash) => {
    const pts = []; for (let i = 0; i <= 256; i++) { const a = (i / 256) * Math.PI * 2; pts.push(new THREE.Vector3(Math.cos(a) * radius, 0, Math.sin(a) * radius)); }
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),
      new THREE.LineDashedMaterial({ color: u.uColor.value, dashSize: dash, gapSize: dash * 0.8, transparent: true, opacity: 0.35, blending: THREE.AdditiveBlending, depthWrite: false }));
    line.material.color = u.uColor.value; // share the colour object so state tweens recolour it
    line.computeLineDistances(); line.rotation.x = tilt; rig.add(line); return line;
  };
  const r1 = ring(1.78, 1.25, 0.18), r2 = ring(1.95, -1.05, 0.05);
  r2.rotation.z = 0.5;

  // --- radial voice spectrum: 120 bars around the core, facing the camera
  const BARS = 120, R0 = 1.5;
  const barGeo = new THREE.PlaneGeometry(0.014, 1);
  barGeo.translate(0, 0.5, 0); // grow outward from the base
  const barMat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.85, blending: THREE.AdditiveBlending, depthWrite: false });
  barMat.color = u.uColor.value;
  const bars = new THREE.InstancedMesh(barGeo, barMat, BARS);
  const spec = new Float32Array(BARS), specTarget = new Float32Array(BARS);
  const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), zAxis = new THREE.Vector3(0, 0, 1), v3 = new THREE.Vector3(), sc = new THREE.Vector3();
  const layoutBars = () => {
    for (let i = 0; i < BARS; i++) {
      const a = (i / BARS) * Math.PI * 2;
      q.setFromAxisAngle(zAxis, a - Math.PI / 2);
      v3.set(Math.cos(a) * R0, Math.sin(a) * R0, 0);
      sc.set(1, 0.015 + spec[i] * 0.34, 1);
      bars.setMatrixAt(i, m4.compose(v3, q, sc));
    }
    bars.instanceMatrix.needsUpdate = true;
  };
  layoutBars();
  scene.add(bars); // not in the rig: the spectrum stays flat to the viewer like a HUD

  // --- shockwave ripples (pool of 3)
  const ripples = [0, 1, 2].map(() => {
    const m = new THREE.Mesh(new THREE.RingGeometry(0.985, 1, 128),
      new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false }));
    scene.add(m); return m;
  });
  let nextRipple = 0;

  // --- cursor tilt (the page's one pointer effect)
  const tilt = { x: 0, y: 0 }, tiltTarget = { x: 0, y: 0 };
  addEventListener("pointermove", (e) => {
    const r = host.getBoundingClientRect();
    const dx = (e.clientX - (r.left + r.width / 2)) / innerWidth, dy = (e.clientY - (r.top + r.height / 2)) / innerHeight;
    tiltTarget.y = Math.max(-1, Math.min(1, dx * 2)) * 0.35;
    tiltTarget.x = Math.max(-1, Math.min(1, dy * 2)) * 0.25;
  }, { passive: true });

  // --- sizing
  const resize = () => {
    const s = canvas.clientWidth || host.clientWidth; renderer.setSize(s, s, false); camera.aspect = 1; camera.updateProjectionMatrix();
  };
  new ResizeObserver(resize).observe(host); resize();

  // --- state + level, smoothed (fast attack, slow release)
  let target = 0, level = 0, ringSpeed = STATES.idle[3], specLive = false;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const tween = (obj, vars) => (window.gsap ? gsap.to(obj, { duration: 0.6, ease: "power3.out", overwrite: "auto", ...vars }) : Object.assign(obj, vars));

  window.JarvisOrb = {
    setState(name) {
      const s = STATES[name] || STATES.idle;
      const c = new THREE.Color(s[0]);
      tween(u.uColor.value, { r: c.r, g: c.g, b: c.b });
      tween(u.uSpeed, { value: reduce ? s[1] * 0.3 : s[1] });
      tween(u.uAmp, { value: s[2] });
      ringSpeed = s[3];
    },
    setLevel(v) {
      target = Math.max(0, Math.min(1, v));
      if (!specLive) { // mic only sends a level: give the ring an organic shape from it
        const t = performance.now() / 1000;
        for (let i = 0; i < BARS; i++) specTarget[i] = target * (0.35 + 0.65 * Math.abs(Math.sin(i * 0.41 + t * 3.1) * Math.cos(i * 0.13 - t * 1.7)));
      }
    },
    /** Frequency bins 0..1 (any length); mirrored so the ring is symmetric. */
    setSpectrum(bins) {
      specLive = !!bins;
      if (!bins) { specTarget.fill(0); return; }
      const half = BARS / 2;
      for (let i = 0; i < half; i++) {
        const v = bins[Math.floor((i / half) * bins.length)] || 0;
        specTarget[i] = v; specTarget[BARS - 1 - i] = v;
      }
    },
    ripple(color) {
      if (!window.gsap || reduce) return;
      const m = ripples[nextRipple++ % ripples.length];
      m.material.color.set(color || STATES.idle[0]);
      gsap.killTweensOf([m.scale, m.material]);
      gsap.fromTo(m.scale, { x: 1.05, y: 1.05 }, { x: 2.1, y: 2.1, duration: 1.1, ease: "expo.out" });
      gsap.fromTo(m.material, { opacity: 0.7 }, { opacity: 0, duration: 1.1, ease: "power2.out" });
    },
    pulse() { if (window.gsap) gsap.fromTo(core.scale, { x: 1.06, y: 1.06, z: 1.06 }, { x: 1, y: 1, z: 1, duration: 0.6, ease: "power3.out" }); },
    intro() { if (window.gsap) gsap.from([core.scale, shell.scale], { x: 0.6, y: 0.6, z: 0.6, duration: 1.2, ease: "expo.out" }); },
  };

  const clock = new THREE.Clock();
  let visible = true;
  document.addEventListener("visibilitychange", () => { visible = !document.hidden; });
  // Adaptive quality: integrated GPUs get a lower resolution / frame rate instead of a stutter.
  let slow = 0, lowPower = false, skip = false;
  renderer.setAnimationLoop(() => {
    if (!visible) return;
    const raw = clock.getDelta();
    if (!lowPower) {
      slow = raw > 0.034 ? slow + 1 : Math.max(0, slow - 1);
      if (slow > 90) { lowPower = true; renderer.setPixelRatio(1); resize(); console.info("orb: low-power mode"); }
    } else if ((skip = !skip)) return; // render every other frame (~30 fps); dt is doubled below
    const dt = Math.min(raw * (lowPower ? 2 : 1), 0.08);
    level += (target - level) * (target > level ? 0.45 : 0.08);
    u.uTime.value += dt;
    u.uLevel.value = level;
    core.rotation.y += dt * 0.08;
    shell.rotation.y -= dt * 0.04; shell.rotation.x += dt * 0.01;
    r1.rotation.z += dt * ringSpeed; r2.rotation.y += dt * ringSpeed * 0.7;
    glow.material.opacity = 0.45 + level * 0.5;
    glow.scale.setScalar(2.1 + level * 0.6);
    // spectrum: fast attack, slow release; idle shows a faint breathing ring
    const idle = 0.04 + 0.03 * Math.sin(u.uTime.value * 1.4);
    for (let i = 0; i < BARS; i++) {
      const goal = Math.max(specTarget[i], idle * (0.6 + 0.4 * Math.sin(i * 0.5 + u.uTime.value)));
      spec[i] += (goal - spec[i]) * (goal > spec[i] ? 0.5 : 0.12);
    }
    layoutBars();
    tilt.x += (tiltTarget.x - tilt.x) * 0.06; tilt.y += (tiltTarget.y - tilt.y) * 0.06;
    rig.rotation.x = tilt.x; rig.rotation.y = tilt.y;
    renderer.render(scene, camera);
  });
  window.dispatchEvent(new Event("orb-ready"));
}

try { init(); } catch (e) { console.warn("WebGL orb unavailable:", e); host.classList.add("no-webgl"); }
