"""The 3D view: the steel as the model actually holds it.

Everything else in the review page is a flat projection the reader drew.
This draws the solids the writer built, through the same geometry kernel an
IFC viewer would use - so it answers a different question. The face views
say "is this what the drawing shows"; this says "is this what we are about
to hand over".

**No library.** The page runs on a machine with nothing sent anywhere, so a
three.js from a CDN is not an option and a bundled copy is a megabyte of
somebody else's code to ship and keep. WebGL is in every browser already:
two shaders and forty lines of matrix arithmetic is the whole dependency.

**Flat shading, on purpose.** Smoothed normals make a coped beam look like a
casting. Steel is flat faces meeting at edges and a cope is a flat face, so
the normals are computed per triangle at load time, which also means the
payload carries no normals at all.

The mesh comes from :mod:`editor.mesh`, one per part with a 4x4 per
instance. Picking is done against instance boxes rather than triangles:
a reviewer wants the piece, and a box test needs no second render pass.
"""

from __future__ import annotations

CSS = """
#three{position:relative;background:var(--bg2,#0f1318);border-radius:10px;
       overflow:hidden;min-height:420px}
#three canvas{display:block;width:100%;height:100%;cursor:grab}
#three canvas:active{cursor:grabbing}
#three .hud{position:absolute;left:10px;bottom:10px;font:11px ui-monospace,
       monospace;color:#8b97a6;pointer-events:none;line-height:1.5}
#three .tools{position:absolute;right:10px;top:10px;display:flex;gap:6px}
#three .tools button{font:11px inherit;padding:4px 9px;border-radius:6px;
       border:1px solid #303a46;background:#1a2028;color:#c7d0da;cursor:pointer}
#three .tools button:hover{background:#232b35}
#three .pick{position:absolute;left:10px;top:10px;font:12px inherit;
       color:#e6edf5;background:#1a2028cc;border:1px solid #303a46;
       border-radius:6px;padding:4px 9px;display:none}
#three .none{position:absolute;inset:0;display:grid;place-items:center;
       color:#6b7684;font:12px inherit;text-align:center;padding:24px}
"""

HTML = """
<section id="sec-three">
  <h3>The solid</h3>
  <div id="three">
    <div class="tools">
      <button data-v="iso">Iso</button>
      <button data-v="top">Top</button>
      <button data-v="front">Front</button>
      <button data-v="end">End</button>
      <button data-v="fit">Fit</button>
    </div>
    <div class="pick" id="three-pick"></div>
    <div class="hud" id="three-hud"></div>
  </div>
</section>
"""

JS = r"""
(function () {
  var box = document.getElementById('three');
  if (!box) return;
  var M = window.__MESH__;
  if (!M || !M.instances || !M.instances.length) {
    box.innerHTML = '<div class="none">' +
      ((M && M.why) || 'no geometry in this model') + '</div>';
    return;
  }

  var cv = document.createElement('canvas');
  box.insertBefore(cv, box.firstChild);
  var gl = cv.getContext('webgl', {antialias: true, alpha: false});
  if (!gl) {
    box.innerHTML = '<div class="none">this browser has no WebGL</div>';
    return;
  }

  // ---- matrices -----------------------------------------------------
  function mul(a, b) {
    var o = new Float32Array(16);
    for (var i = 0; i < 4; i++) for (var j = 0; j < 4; j++) {
      var s = 0;
      for (var k = 0; k < 4; k++) s += a[k * 4 + j] * b[i * 4 + k];
      o[i * 4 + j] = s;
    }
    return o;
  }
  function perspective(fovy, aspect, near, far) {
    var f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
    return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0,
      0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0]);
  }
  function lookAt(eye, at, up) {
    function sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
    function norm(v) {
      var l = Math.hypot(v[0], v[1], v[2]) || 1;
      return [v[0] / l, v[1] / l, v[2] / l];
    }
    function cross(a, b) {
      return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
              a[0] * b[1] - a[1] * b[0]];
    }
    function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
    var z = norm(sub(eye, at)), x = norm(cross(up, z)), y = cross(z, x);
    return new Float32Array([
      x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
      -dot(x, eye), -dot(y, eye), -dot(z, eye), 1]);
  }

  // ---- shaders ------------------------------------------------------
  function shader(type, src) {
    var s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS))
      throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  var prog = gl.createProgram();
  gl.attachShader(prog, shader(gl.VERTEX_SHADER,
    'attribute vec3 p;attribute vec3 n;uniform mat4 mvp;uniform mat4 mdl;' +
    'varying vec3 vn;void main(){vn=mat3(mdl)*n;gl_Position=mvp*vec4(p,1.0);}'));
  gl.attachShader(prog, shader(gl.FRAGMENT_SHADER,
    'precision mediump float;varying vec3 vn;uniform vec3 col;' +
    'void main(){vec3 n=normalize(vn);' +
    'vec3 k=normalize(vec3(0.35,0.75,0.55));' +
    'vec3 f=normalize(vec3(-0.5,-0.4,0.3));' +
    'float d=max(dot(n,k),0.0)*0.62+max(dot(n,f),0.0)*0.22+0.34;' +
    'gl_FragColor=vec4(col*d,1.0);}'));
  gl.linkProgram(prog);
  gl.useProgram(prog);
  var aP = gl.getAttribLocation(prog, 'p'), aN = gl.getAttribLocation(prog, 'n');
  var uMVP = gl.getUniformLocation(prog, 'mvp');
  var uMDL = gl.getUniformLocation(prog, 'mdl');
  var uCOL = gl.getUniformLocation(prog, 'col');

  // ---- buffers: expanded to flat-shaded triangles -------------------
  // The payload carries no normals; steel is flat faces and a smoothed
  // cope looks like a casting. Computed here, once, per triangle.
  var bufs = {};
  Object.keys(M.meshes).forEach(function (key) {
    var m = M.meshes[key], v = m.v, f = m.f;
    var pos = new Float32Array(f.length * 3), nor = new Float32Array(f.length * 3);
    for (var i = 0; i < f.length; i += 3) {
      var a = f[i] * 3, b = f[i + 1] * 3, c = f[i + 2] * 3;
      var ax = v[a], ay = v[a + 1], az = v[a + 2];
      var bx = v[b], by = v[b + 1], bz = v[b + 2];
      var cx2 = v[c], cy = v[c + 1], cz = v[c + 2];
      var ux = bx - ax, uy = by - ay, uz = bz - az;
      var wx = cx2 - ax, wy = cy - ay, wz = cz - az;
      var nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx;
      var l = Math.hypot(nx, ny, nz) || 1;
      nx /= l; ny /= l; nz /= l;
      var t = i * 3;
      pos[t] = ax; pos[t + 1] = ay; pos[t + 2] = az;
      pos[t + 3] = bx; pos[t + 4] = by; pos[t + 5] = bz;
      pos[t + 6] = cx2; pos[t + 7] = cy; pos[t + 8] = cz;
      for (var k = 0; k < 3; k++) {
        nor[t + k * 3] = nx; nor[t + k * 3 + 1] = ny; nor[t + k * 3 + 2] = nz;
      }
    }
    var pb = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, pb);
    gl.bufferData(gl.ARRAY_BUFFER, pos, gl.STATIC_DRAW);
    var nb = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, nb);
    gl.bufferData(gl.ARRAY_BUFFER, nor, gl.STATIC_DRAW);
    bufs[key] = {p: pb, n: nb, count: f.length};
  });

  // ---- instance boxes, for framing and for picking ------------------
  function boxOf(inst) {
    var m = inst.m, v = M.meshes[inst.g].v;
    var lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (var i = 0; i < v.length; i += 3) {
      var x = v[i], y = v[i + 1], z = v[i + 2];
      var p = [m[0] * x + m[4] * y + m[8] * z + m[12],
               m[1] * x + m[5] * y + m[9] * z + m[13],
               m[2] * x + m[6] * y + m[10] * z + m[14]];
      for (var k = 0; k < 3; k++) {
        if (p[k] < lo[k]) lo[k] = p[k];
        if (p[k] > hi[k]) hi[k] = p[k];
      }
    }
    return {lo: lo, hi: hi};
  }
  M.instances.forEach(function (inst) { inst.box = boxOf(inst); });

  var bb = M.bbox;
  var mid = [(bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2, (bb[2] + bb[5]) / 2];
  var span = Math.max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2], 1);

  var cam = {yaw: -0.9, pitch: 0.55, dist: span * 1.5, at: mid.slice()};

  // Frame the box rather than a sphere around it. A 6 m beam seen at an
  // angle has a bounding sphere 6 m across whichever way it lies, so a
  // sphere fit leaves a long member filling a third of the panel and most
  // of the view empty. The eight corners are projected and the distance
  // scaled by how far the worst of them falls outside the frame - twice,
  // which is enough to settle because the correction is almost linear.
  // ``box`` defaults to the whole job. Given one, the camera frames that
  // instead - which is the only way a part is legible here: these sheets
  // are part lists, so the writer lays the pieces on a nominal rack and
  // this one is 37 m long. Fitting all of it draws 164 pieces as a smudge.
  function fit(box) {
    var b = box || {lo: [bb[0], bb[1], bb[2]], hi: [bb[3], bb[4], bb[5]]};
    var reach = Math.max(b.hi[0] - b.lo[0], b.hi[1] - b.lo[1],
                         b.hi[2] - b.lo[2], 1);
    cam.at = [(b.lo[0] + b.hi[0]) / 2, (b.lo[1] + b.hi[1]) / 2,
              (b.lo[2] + b.hi[2]) / 2];
    cam.dist = reach * 1.5;
    var corners = [];
    for (var i = 0; i < 8; i++)
      corners.push([(i & 1) ? b.hi[0] : b.lo[0],
                    (i & 2) ? b.hi[1] : b.lo[1],
                    (i & 4) ? b.hi[2] : b.lo[2]]);
    var w = Math.max(box.clientWidth, 1), h = Math.max(box.clientHeight, 420);
    for (var pass = 0; pass < 2; pass++) {
      var ce = Math.cos(cam.pitch), se = Math.sin(cam.pitch);
      var eye = [cam.at[0] + cam.dist * ce * Math.cos(cam.yaw),
                 cam.at[1] + cam.dist * ce * Math.sin(cam.yaw),
                 cam.at[2] + cam.dist * se];
      var vp = mul(perspective(0.9, w / h, Math.max(span / 1000, 1),
                               span * 12),
                   lookAt(eye, cam.at, [0, 0, 1]));
      var worst = 0;
      corners.forEach(function (c) {
        var o = [0, 0, 0, 0];
        for (var r = 0; r < 4; r++)
          o[r] = vp[r] * c[0] + vp[4 + r] * c[1] + vp[8 + r] * c[2] + vp[12 + r];
        if (o[3] <= 0) { worst = Math.max(worst, 2); return; }
        worst = Math.max(worst, Math.abs(o[0] / o[3]), Math.abs(o[1] / o[3]));
      });
      if (worst > 0) cam.dist *= worst * 1.06;
    }
    span = reach;            // zoom and near/far follow what is framed
  }

  function setView(which) {
    // A member is built along X, so looking down X is the END of it and
    // looking along Y is the elevation. Named the other way round, "Front"
    // showed the section and "End" showed the side - the two views a
    // fabricator is least likely to confuse, confused.
    if (which === 'top') { cam.yaw = 0; cam.pitch = 1.5607; }
    else if (which === 'front') { cam.yaw = -Math.PI / 2; cam.pitch = 0; }
    else if (which === 'end') { cam.yaw = 0; cam.pitch = 0; }
    else if (which === 'iso') { cam.yaw = -0.9; cam.pitch = 0.55; }
    if (which === 'fit') {
      selected = null;
      var tag = document.getElementById('three-pick');
      if (tag) tag.style.display = 'none';   // nothing is picked any more
    }
    fit(which === 'fit' ? null : boxOfSelection());
    draw();
  }

  // Every instance of the selected part, as one box. A part can be placed
  // several times - eight copies of a cleat are one row on the schedule -
  // so selecting it has to frame all of them, not an arbitrary one.
  function boxOfSelection() {
    if (!selected) return null;
    var lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    var any = false;
    M.instances.forEach(function (inst) {
      if (inst.id !== selected) return;
      any = true;
      for (var k = 0; k < 3; k++) {
        if (inst.box.lo[k] < lo[k]) lo[k] = inst.box.lo[k];
        if (inst.box.hi[k] > hi[k]) hi[k] = inst.box.hi[k];
      }
    });
    return any ? {lo: lo, hi: hi} : null;
  }

  // ---- draw ---------------------------------------------------------
  var selected = null;
  var PLAIN = [0.62, 0.68, 0.74], PICKED = [0.98, 0.72, 0.26];
  // A piece on the nominal rack is drawn cooler and duller, so it
  // never reads as a part standing where the drawing put it.
  var NOMINAL = [0.40, 0.47, 0.57];

  function draw() {
    var w = box.clientWidth, h = Math.max(box.clientHeight, 420);
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (cv.width !== w * dpr || cv.height !== h * dpr) {
      cv.width = w * dpr; cv.height = h * dpr;
      cv.style.width = w + 'px'; cv.style.height = h + 'px';
    }
    gl.viewport(0, 0, cv.width, cv.height);
    gl.enable(gl.DEPTH_TEST);
    gl.clearColor(0.059, 0.075, 0.094, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

    var ce = Math.cos(cam.pitch), se = Math.sin(cam.pitch);
    var eye = [cam.at[0] + cam.dist * ce * Math.cos(cam.yaw),
               cam.at[1] + cam.dist * ce * Math.sin(cam.yaw),
               cam.at[2] + cam.dist * se];
    var view = lookAt(eye, cam.at, [0, 0, 1]);
    var proj = perspective(0.9, w / h, Math.max(span / 1000, 1), span * 12);
    var vp = mul(proj, view);

    gl.enableVertexAttribArray(aP); gl.enableVertexAttribArray(aN);
    M.instances.forEach(function (inst) {
      var b = bufs[inst.g];
      if (!b) return;
      var mdl = new Float32Array(inst.m);
      gl.uniformMatrix4fv(uMVP, false, mul(vp, mdl));
      gl.uniformMatrix4fv(uMDL, false, mdl);
      var on = selected && inst.id === selected;
      gl.uniform3fv(uCOL, new Float32Array(
        on ? PICKED : (inst.nominal ? NOMINAL : PLAIN)));
      gl.bindBuffer(gl.ARRAY_BUFFER, b.p);
      gl.vertexAttribPointer(aP, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, b.n);
      gl.vertexAttribPointer(aN, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, b.count);
    });

    var hud = document.getElementById('three-hud');
    if (hud) hud.textContent =
      M.instances.length + ' piece(s)' +
      (M.nominal ? ', ' + M.nominal + ' on a nominal rack (not erected)' : '') +
      ' · ' +
      Math.round(bb[3] - bb[0]) + ' × ' + Math.round(bb[4] - bb[1]) +
      ' × ' + Math.round(bb[5] - bb[2]) + ' mm';
  }

  // ---- interaction --------------------------------------------------
  var drag = null;
  cv.addEventListener('mousedown', function (e) {
    drag = {x: e.clientX, y: e.clientY, pan: e.shiftKey || e.button === 2,
            moved: false};
  });
  window.addEventListener('mouseup', function (e) {
    if (drag && !drag.moved) pick(e);
    drag = null;
  });
  window.addEventListener('mousemove', function (e) {
    if (!drag) return;
    var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    drag.x = e.clientX; drag.y = e.clientY;
    if (drag.pan) {
      var k = cam.dist / 600;
      cam.at[0] -= dx * k * Math.sin(cam.yaw);
      cam.at[1] += dx * k * Math.cos(cam.yaw);
      cam.at[2] += dy * k;
    } else {
      cam.yaw -= dx * 0.008;
      cam.pitch = Math.max(-1.53, Math.min(1.53, cam.pitch + dy * 0.008));
    }
    draw();
  });
  cv.addEventListener('contextmenu', function (e) { e.preventDefault(); });
  cv.addEventListener('wheel', function (e) {
    e.preventDefault();
    cam.dist *= e.deltaY > 0 ? 1.12 : 0.89;
    cam.dist = Math.max(span / 50, Math.min(span * 20, cam.dist));
    draw();
  }, {passive: false});

  // Picking against instance boxes: a reviewer wants the piece, and a box
  // test needs no second render pass and no id-colour buffer.
  function pick(e) {
    var r = cv.getBoundingClientRect();
    var nx = ((e.clientX - r.left) / r.width) * 2 - 1;
    var ny = 1 - ((e.clientY - r.top) / r.height) * 2;
    var ce = Math.cos(cam.pitch), se = Math.sin(cam.pitch);
    var eye = [cam.at[0] + cam.dist * ce * Math.cos(cam.yaw),
               cam.at[1] + cam.dist * ce * Math.sin(cam.yaw),
               cam.at[2] + cam.dist * se];
    var view = lookAt(eye, cam.at, [0, 0, 1]);
    var proj = perspective(0.9, r.width / r.height,
                           Math.max(span / 1000, 1), span * 12);
    var inv = invert(mul(proj, view));
    if (!inv) return;
    var a = apply(inv, [nx, ny, -1, 1]), b = apply(inv, [nx, ny, 1, 1]);
    var dir = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    var best = null, bestT = Infinity;
    M.instances.forEach(function (inst) {
      var t = hit(a, dir, inst.box);
      if (t !== null && t < bestT) { bestT = t; best = inst; }
    });
    selected = best ? best.id : null;
    var tag = document.getElementById('three-pick');
    if (tag) {
      tag.style.display = best ? 'block' : 'none';
      if (best) tag.textContent = best.name || best.id;
    }
    if (best && typeof window.select === 'function') {
      try { window.select(best.id); } catch (err) { /* list may not hold it */ }
    }
    draw();
  }
  function apply(m, v) {
    var o = [0, 0, 0, 0];
    for (var i = 0; i < 4; i++)
      o[i] = m[i] * v[0] + m[4 + i] * v[1] + m[8 + i] * v[2] + m[12 + i] * v[3];
    return [o[0] / o[3], o[1] / o[3], o[2] / o[3]];
  }
  function hit(o, d, box) {
    var t0 = -Infinity, t1 = Infinity;
    for (var i = 0; i < 3; i++) {
      if (Math.abs(d[i]) < 1e-9) {
        if (o[i] < box.lo[i] || o[i] > box.hi[i]) return null;
        continue;
      }
      var a = (box.lo[i] - o[i]) / d[i], b = (box.hi[i] - o[i]) / d[i];
      if (a > b) { var tmp = a; a = b; b = tmp; }
      if (a > t0) t0 = a;
      if (b < t1) t1 = b;
      if (t0 > t1) return null;
    }
    return t0;
  }
  function invert(m) {
    var inv = new Float32Array(16), i;
    inv[0] = m[5]*m[10]*m[15]-m[5]*m[11]*m[14]-m[9]*m[6]*m[15]+m[9]*m[7]*m[14]+m[13]*m[6]*m[11]-m[13]*m[7]*m[10];
    inv[4] = -m[4]*m[10]*m[15]+m[4]*m[11]*m[14]+m[8]*m[6]*m[15]-m[8]*m[7]*m[14]-m[12]*m[6]*m[11]+m[12]*m[7]*m[10];
    inv[8] = m[4]*m[9]*m[15]-m[4]*m[11]*m[13]-m[8]*m[5]*m[15]+m[8]*m[7]*m[13]+m[12]*m[5]*m[11]-m[12]*m[7]*m[9];
    inv[12] = -m[4]*m[9]*m[14]+m[4]*m[10]*m[13]+m[8]*m[5]*m[14]-m[8]*m[6]*m[13]-m[12]*m[5]*m[10]+m[12]*m[6]*m[9];
    inv[1] = -m[1]*m[10]*m[15]+m[1]*m[11]*m[14]+m[9]*m[2]*m[15]-m[9]*m[3]*m[14]-m[13]*m[2]*m[11]+m[13]*m[3]*m[10];
    inv[5] = m[0]*m[10]*m[15]-m[0]*m[11]*m[14]-m[8]*m[2]*m[15]+m[8]*m[3]*m[14]+m[12]*m[2]*m[11]-m[12]*m[3]*m[10];
    inv[9] = -m[0]*m[9]*m[15]+m[0]*m[11]*m[13]+m[8]*m[1]*m[15]-m[8]*m[3]*m[13]-m[12]*m[1]*m[11]+m[12]*m[3]*m[9];
    inv[13] = m[0]*m[9]*m[14]-m[0]*m[10]*m[13]-m[8]*m[1]*m[14]+m[8]*m[2]*m[13]+m[12]*m[1]*m[10]-m[12]*m[2]*m[9];
    inv[2] = m[1]*m[6]*m[15]-m[1]*m[7]*m[14]-m[5]*m[2]*m[15]+m[5]*m[3]*m[14]+m[13]*m[2]*m[7]-m[13]*m[3]*m[6];
    inv[6] = -m[0]*m[6]*m[15]+m[0]*m[7]*m[14]+m[4]*m[2]*m[15]-m[4]*m[3]*m[14]-m[12]*m[2]*m[7]+m[12]*m[3]*m[6];
    inv[10] = m[0]*m[5]*m[15]-m[0]*m[7]*m[13]-m[4]*m[1]*m[15]+m[4]*m[3]*m[13]+m[12]*m[1]*m[7]-m[12]*m[3]*m[5];
    inv[14] = -m[0]*m[5]*m[14]+m[0]*m[6]*m[13]+m[4]*m[1]*m[14]-m[4]*m[2]*m[13]-m[12]*m[1]*m[6]+m[12]*m[2]*m[5];
    inv[3] = -m[1]*m[6]*m[11]+m[1]*m[7]*m[10]+m[5]*m[2]*m[11]-m[5]*m[3]*m[10]-m[9]*m[2]*m[7]+m[9]*m[3]*m[6];
    inv[7] = m[0]*m[6]*m[11]-m[0]*m[7]*m[10]-m[4]*m[2]*m[11]+m[4]*m[3]*m[10]+m[8]*m[2]*m[7]-m[8]*m[3]*m[6];
    inv[11] = -m[0]*m[5]*m[11]+m[0]*m[7]*m[9]+m[4]*m[1]*m[11]-m[4]*m[3]*m[9]-m[8]*m[1]*m[7]+m[8]*m[3]*m[5];
    inv[15] = m[0]*m[5]*m[10]-m[0]*m[6]*m[9]-m[4]*m[1]*m[10]+m[4]*m[2]*m[9]+m[8]*m[1]*m[6]-m[8]*m[2]*m[5];
    var det = m[0]*inv[0]+m[1]*inv[4]+m[2]*inv[8]+m[3]*inv[12];
    if (!det) return null;
    det = 1.0 / det;
    for (i = 0; i < 16; i++) inv[i] *= det;
    return inv;
  }

  box.querySelectorAll('.tools button').forEach(function (b) {
    b.onclick = function () { setView(b.dataset.v); };
  });
  window.addEventListener('resize', draw);

  // The flat views and the solid answer to the same selection.
  // Called when a part is picked anywhere - the list, a table row, or the
  // solid itself. Framing it is the point: on a 37 m rack an unframed
  // highlight is a part you still cannot see.
  window.show3d = function (mark) {
    selected = mark;
    var box = boxOfSelection();
    if (box) fit(box);
    var tag = document.getElementById('three-pick');
    if (tag) {
      var inst = M.instances.filter(function (i) { return i.id === mark; });
      tag.style.display = inst.length ? 'block' : 'none';
      if (inst.length) {
        tag.textContent = (inst[0].name || mark) +
          (inst.length > 1 ? '  ×' + inst.length : '');
      }
    }
    draw();
  };
  fit();
  draw();
})();
"""


#: What a page gets when there is nothing to draw, so the caller never has
#: to build the shape of this dictionary itself.
EMPTY = {"meshes": {}, "instances": [], "bbox": [0, 0, 0, 0, 0, 0],
         "triangles": 0, "why": "no geometry"}
