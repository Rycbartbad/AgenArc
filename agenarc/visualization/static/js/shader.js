/* Full-Viewport Organic Sparse WebGL GLSL Aurora Shader
 * Frame-rate independent (dt exponential damping) & speed independent (position/presence-driven curl).
 */
(function () {
  const VERT_SRC = `
    attribute vec2 a_pos;
    varying vec2 v_uv;
    void main() {
      v_uv = a_pos * 0.5 + 0.5;
      gl_Position = vec4(a_pos, 0.0, 1.0);
    }
  `;

  const FRAG_SRC = `
    #ifdef GL_FRAGMENT_PRECISION_HIGH
      precision highp float;
    #else
      precision mediump float;
    #endif
    varying vec2 v_uv;
    uniform float u_time;
    uniform vec2 u_res;
    uniform float u_light;
    uniform vec2 u_cursor;
    uniform float u_presence;
    uniform float u_dim;
    uniform vec3 u_bg;

    // Interleaved Gradient Noise for banding-free 8-bit quantization
    float ign(vec2 p) {
      return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715))));
    }

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }

    float noise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      vec2 u = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash(i + vec2(0.0, 0.0)), hash(i + vec2(1.0, 0.0)), u.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
        u.y
      );
    }

    float fbm(vec2 p) {
      float v = 0.0;
      float a = 0.5;
      mat2 rot = mat2(0.8, 0.6, -0.6, 0.8);
      for (int i = 0; i < 4; i++) {
        v += a * noise(p);
        p = rot * p * 2.02 + vec2(1.7, 9.2);
        a *= 0.5;
      }
      return v;
    }

    void main() {
      vec2 aspect = vec2(u_res.x / max(u_res.y, 1.0), 1.0);
      vec2 uv = (v_uv - 0.5) * aspect;
      float t = u_time * 0.12;

      // Speed-independent, frame-rate-independent local silk curl around cursor position.
      // Amplitude depends solely on smooth presence & organic noise-warped distance (never pointer velocity).
      vec2 curP = (u_cursor - 0.5) * aspect;
      vec2 d = uv - curP;
      float nWarp = noise(uv * 2.4 + vec2(t * 0.6, -t * 0.4));
      vec2 anisoD = d * vec2(1.0 + (nWarp - 0.5) * 0.65, 1.0 - (nWarp - 0.5) * 0.65);
      float localInfluence = exp(-dot(anisoD, anisoD) * 2.9) * u_presence;

      float curlAngle = (nWarp - 0.5) * 1.1 + t * 0.3;
      float ca = cos(curlAngle);
      float sa = sin(curlAngle);
      vec2 perturb = (mat2(ca, -sa, sa, ca) * vec2(-d.y, d.x)) * 0.38 * localInfluence;

      // Soft diffused FBM silk (frosted in float space without 8-bit CSS blur banding)
      vec2 p = uv + perturb * 0.45;
      vec2 q = vec2(
        fbm(p * 1.15 + vec2(t, -t * 0.55)),
        fbm(p * 1.15 + vec2(-t * 0.45, t * 0.70) + vec2(4.1, 1.9))
      );
      vec2 r = vec2(
        fbm(p * 1.35 + 1.25 * q + vec2(t * 0.28, 2.3) + perturb * 0.45),
        fbm(p * 1.35 + 1.25 * q + vec2(5.3, -t * 0.24) - perturb * 0.35)
      );
      float f = fbm(p * 1.22 + 1.10 * r);

      // Wide, diffused silk envelope
      vec2 warpedCenter = uv + (q - 0.5) * 0.58 + (r - 0.5) * 0.36;
      float ribbon = exp(-dot(warpedCenter * vec2(0.60, 1.02), warpedCenter * vec2(0.60, 1.02)) * 2.1);

      float wisp = smoothstep(0.32, 0.94, f * 0.84 + ribbon * 0.46 + localInfluence * 0.11 * f);
      float alpha = wisp * clamp(ribbon + localInfluence * 0.18 * smoothstep(0.35, 0.88, f), 0.0, 1.0) * mix(0.42, 0.26, u_light) * u_dim;

      // Dark mode palette: sapphire -> violet -> cyan silk
      vec3 dCol = mix(vec3(0.16, 0.38, 0.92), vec3(0.54, 0.26, 0.88), smoothstep(0.28, 0.82, q.x));
      dCol = mix(dCol, vec3(0.12, 0.78, 0.90), smoothstep(0.44, 0.90, r.y) * 0.68);
      dCol += vec3(0.05, 0.18, 0.24) * localInfluence * smoothstep(0.46, 0.88, f);

      // Light mode palette: periwinkle -> lavender -> aqua silk
      vec3 lCol = mix(vec3(0.36, 0.58, 0.98), vec3(0.64, 0.46, 0.96), smoothstep(0.28, 0.82, q.x));
      lCol = mix(lCol, vec3(0.24, 0.78, 0.88), smoothstep(0.44, 0.90, r.y) * 0.58);

      vec3 col = mix(dCol, lCol, u_light);
      // Blend against canvas background in 32-bit float + imperceptible +/-0.5 LSB IGN dither
      vec3 blended = mix(u_bg, col, clamp(alpha, 0.0, 1.0));
      float dither = (ign(gl_FragCoord.xy) - 0.5) / 255.0;
      float dMask = smoothstep(0.0, 0.01, alpha);
      gl_FragColor = vec4(clamp(blended + dither * dMask, 0.0, 1.0), 1.0);
    }
  `;

  let gl = null;
  let canvas = null;
  let rafId = null;
  let uTime, uRes, uLight, uCursor, uPresence, uDim, uBg;
  let cachedBgLight = -1;
  let cachedBgRgb = [17 / 255, 19 / 255, 24 / 255];

  function readBgRgb(isLight) {
    if (cachedBgLight === isLight) return cachedBgRgb;
    cachedBgLight = isLight;
    const raw = getComputedStyle(document.body).getPropertyValue('--bg-canvas').trim();
    const m = raw.match(/^#([0-9a-f]{6})$/i);
    if (m) {
      const n = parseInt(m[1], 16);
      cachedBgRgb = [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
    } else {
      cachedBgRgb = isLight ? [243 / 255, 246 / 255, 252 / 255] : [17 / 255, 19 / 255, 24 / 255];
    }
    return cachedBgRgb;
  }
  let startMs = performance.now();
  let lastMs = startMs;

  let target = [0.5, 0.5];
  let cursor = [0.5, 0.5];
  let presence = 0.0;
  let targetPresence = 0.0;
  let dimVal = 1.0;

  // Frame-rate-independent exponential smoothing factor: 1 - exp(-dt / tau)
  function expAlpha(dt, tau) {
    return 1.0 - Math.exp(-dt / Math.max(tau, 1e-4));
  }

  function compile(type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      gl.deleteShader(sh);
      return null;
    }
    return sh;
  }

  function resize() {
    if (!canvas || !gl) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const w = Math.max(1, Math.floor(canvas.clientWidth * dpr));
    const h = Math.max(1, Math.floor(canvas.clientHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
    }
  }

  function frame(now) {
    if (!gl || !canvas || document.hidden || (window.Studio && window.Studio.mainView !== 'chat')) {
      rafId = null;
      return;
    }
    resize();

    const dt = Math.min(Math.max((now - lastMs) * 0.001, 0), 0.05);
    lastMs = now;

    // Continuous-time exponential damping: identical feel across 30/60/120/240Hz
    const kCur = expAlpha(dt, 0.28);
    cursor[0] += (target[0] - cursor[0]) * kCur;
    cursor[1] += (target[1] - cursor[1]) * kCur;

    const kPres = expAlpha(dt, targetPresence > presence ? 0.35 : 0.70);
    presence += (targetPresence - presence) * kPres;

    const isLight = document.body.classList.contains('light-mode') ? 1.0 : 0.0;
    const chatMainEl = document.getElementById('chatMain');
    const targetDim = (chatMainEl && chatMainEl.classList.contains('has-messages')) ? 0.22 : 1.0;
    dimVal += (targetDim - dimVal) * expAlpha(dt, 0.22);

    gl.clearColor(0.0, 0.0, 0.0, 0.0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform1f(uTime, (now - startMs) * 0.001);
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uLight, isLight);
    gl.uniform2f(uCursor, cursor[0], cursor[1]);
    gl.uniform1f(uPresence, presence);
    gl.uniform1f(uDim, dimVal);
    const bg = readBgRgb(isLight);
    gl.uniform3f(uBg, bg[0], bg[1], bg[2]);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    rafId = requestAnimationFrame(frame);
  }

  function start() {
    if (!gl || rafId !== null) return;
    if (document.hidden || (window.Studio && window.Studio.mainView !== 'chat')) return;
    lastMs = performance.now();
    rafId = requestAnimationFrame(frame);
  }

  function initChatShader() {
    canvas = document.getElementById('chatShaderCanvas');
    if (!canvas) return;
    gl = canvas.getContext('webgl', {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      preserveDrawingBuffer: false,
    });
    if (!gl) return;

    const vs = compile(gl.VERTEX_SHADER, VERT_SRC);
    const fs = compile(gl.FRAGMENT_SHADER, FRAG_SRC);
    if (!vs || !fs) { gl = null; return; }

    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { gl = null; return; }
    gl.useProgram(prog);

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(prog, 'a_pos');
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

    uTime = gl.getUniformLocation(prog, 'u_time');
    uRes = gl.getUniformLocation(prog, 'u_res');
    uLight = gl.getUniformLocation(prog, 'u_light');
    uCursor = gl.getUniformLocation(prog, 'u_cursor');
    uPresence = gl.getUniformLocation(prog, 'u_presence');
    uDim = gl.getUniformLocation(prog, 'u_dim');
    uBg = gl.getUniformLocation(prog, 'u_bg');

    const chatMain = document.getElementById('chatMain');
    if (chatMain) {
      chatMain.addEventListener('mousemove', (e) => {
        const r = chatMain.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          target[0] = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
          target[1] = 1.0 - Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
          targetPresence = 1.0;
        }
      }, { passive: true });
      chatMain.addEventListener('mouseleave', () => {
        targetPresence = 0.0;
      }, { passive: true });
    }

    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) start();
    });
    window.addEventListener('resize', resize, { passive: true });
    resize();
    start();
  }

  window.initChatShader = initChatShader;
  window.syncChatShader = start;
})();
