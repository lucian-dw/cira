/* CIRA — Procedural Scientific Visuals (Canvas 2D & SVG)
 * Zero external dependencies. HiDPI Canvas 2D physical field renderers +
 * responsive SVG numerical convergence trajectory renderer.
 * Exposes window.CIRA_VISUALS.
 */
(function (global) {
  'use strict';

  var SVG_NS = 'http://www.w3.org/2000/svg';

  /* Harmonized with site/styles/tokens.css — restrained monochrome-sage-forest palette */
  var PALETTE = {
    paper: '#ffffff',
    labTint: '#f5f8f6',
    sageWash: '#e8f2ec',
    forest: '#17694c',
    forestDeep: '#12523b',
    ink: '#1e2723',
    inkMuted: '#5c6861',
    hairline: '#dde4df',
    gridLine: '#e6ece8',
    axisLine: '#c4cfc8',
    /* Distinguishable restrained series tones (paired with dash patterns) */
    series: ['#17694c', '#3c6e71', '#8b7355', '#526b5c']
  };

  /* Sequential perceptual colormap: warm lab-ivory -> sage -> laboratory teal -> deep forest */
  var SEQ_STOPS = [
    { t: 0.00, r: 247, g: 249, b: 245 },
    { t: 0.22, r: 222, g: 236, b: 227 },
    { t: 0.46, r: 155, g: 197, b: 177 },
    { t: 0.70, r: 70,  g: 144, b: 118 },
    { t: 0.88, r: 23,  g: 105, b: 76  },
    { t: 1.00, r: 17,  g: 48,  b: 39  }
  ];

  /* Restrained laboratory thoracic CT LUT (dark air/lungs -> sage tissue -> ivory cortical bone) */
  var CT_STOPS = [
    { t: 0.00, r: 20,  g: 35,  b: 30  },
    { t: 0.16, r: 31,  g: 58,  b: 49  },
    { t: 0.36, r: 53,  g: 97,  b: 81  },
    { t: 0.56, r: 95,  g: 148, b: 125 },
    { t: 0.78, r: 159, g: 200, b: 182 },
    { t: 0.92, r: 216, g: 235, b: 226 },
    { t: 1.00, r: 244, g: 250, b: 247 }
  ];

  /* Diverging restrained colormap for EIT conductivity contrast (resistive <-> saline <-> conductive) */
  var DIV_STOPS = [
    { t: 0.00, r: 168, g: 137, b: 96  },
    { t: 0.24, r: 218, g: 205, b: 184 },
    { t: 0.50, r: 242, g: 246, b: 242 },
    { t: 0.74, r: 112, g: 172, b: 147 },
    { t: 1.00, r: 23,  g: 105, b: 76  }
  ];

  function clamp(v, lo, hi) {
    return v < lo ? lo : (v > hi ? hi : v);
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function smoothstep(edge0, edge1, x) {
    var t = clamp((x - edge0) / (edge1 - edge0), 0, 1);
    return t * t * (3 - 2 * t);
  }

  function sampleStops(stops, t) {
    var u = clamp(t, 0, 1);
    for (var i = 0; i < stops.length - 1; i++) {
      var a = stops[i];
      var b = stops[i + 1];
      if (u <= b.t || i === stops.length - 2) {
        var f = (b.t - a.t) > 0 ? (u - a.t) / (b.t - a.t) : 0;
        return [
          Math.round(lerp(a.r, b.r, f)),
          Math.round(lerp(a.g, b.g, f)),
          Math.round(lerp(a.b, b.b, f))
        ];
      }
    }
    var last = stops[stops.length - 1];
    return [last.r, last.g, last.b];
  }

  function evalSequentialRGB(t) {
    return sampleStops(SEQ_STOPS, t);
  }

  function evalDivergingRGB(t) {
    return sampleStops(DIV_STOPS, t);
  }

  function evalCtRGB(t) {
    return sampleStops(CT_STOPS, t);
  }

  function rgbCss(rgb, alpha) {
    if (alpha === undefined) {
      return 'rgb(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ')';
    }
    return 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + alpha + ')';
  }

  /* Deterministic PRNG (Mulberry32) so frames never jitter */
  function mulberry32(seed) {
    var s = seed >>> 0;
    return function () {
      s += 0x6d2b79f5;
      var t = Math.imul(s ^ (s >>> 15), 1 | s);
      t ^= t + Math.imul(t ^ (t >>> 7), 61 | t);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  /* Separable box blur (2 passes approximates Gaussian cleanly) */
  function blurGrid(src, n, radius) {
    var tmp = new Float32Array(n * n);
    var dst = new Float32Array(n * n);
    var x, y, k, sum, count;

    function pass(input, output, horizontal) {
      for (y = 0; y < n; y++) {
        for (x = 0; x < n; x++) {
          sum = 0;
          count = 0;
          for (k = -radius; k <= radius; k++) {
            var xi = horizontal ? clamp(x + k, 0, n - 1) : x;
            var yi = horizontal ? y : clamp(y + k, 0, n - 1);
            sum += input[yi * n + xi];
            count++;
          }
          output[y * n + x] = sum / count;
        }
      }
    }

    pass(src, tmp, true);
    pass(tmp, dst, false);
    pass(dst, tmp, true);
    pass(tmp, dst, false);
    return dst;
  }

  /* =========================================================================
   * 1. Precomputed Phantom Fields (cached once, fast 60fps progress blending)
   * ========================================================================= */
  var CACHE = {
    usct: null,
    ct: null,
    eitMesh: null
  };

  function getUsctBuffers() {
    if (CACHE.usct) return CACHE.usct;
    var n = 168;
    var fine = new Float32Array(n * n);
    var refraction = new Float32Array(n * n);
    var rng = mulberry32(14801560);

    for (var yi = 0; yi < n; yi++) {
      var v = (yi / (n - 1)) * 2 - 1;
      for (var xi = 0; xi < n; xi++) {
        var u = (xi / (n - 1)) * 2 - 1;
        var r = Math.hypot(u, v);
        var idx = yi * n + xi;

        if (r > 0.89) {
          fine[idx] = 0.0;
          continue;
        }

        var theta = Math.atan2(v, u);
        var breastR = 0.62 + 0.036 * Math.cos(2 * theta - 0.55) + 0.022 * Math.sin(3 * theta + 0.35);

        /* Water background (~1480 m/s) */
        var val = 0.08;

        if (r <= breastR) {
          var edgeDist = breastR - r;
          /* Adipose base tissue (~1498 m/s) */
          val = 0.24;

          /* Thin acoustic skin boundary (~1524 m/s) */
          if (edgeDist < 0.042) {
            val = lerp(0.50, 0.24, smoothstep(0.008, 0.042, edgeDist));
          }

          /* Fibroglandular lobular structure (~1526-1538 m/s) */
          var d1 = Math.hypot((u - 0.04) / 0.34, (v + 0.02) / 0.28);
          var lobe1 = Math.exp(-d1 * d1 * 2.1);
          var d2 = Math.hypot((u + 0.16) / 0.26, (v - 0.12) / 0.22);
          var lobe2 = Math.exp(-d2 * d2 * 2.4);
          var ripple = 0.5 + 0.5 * Math.sin(u * 13.0 + Math.cos(v * 9.5)) * Math.cos(v * 11.0 - u * 5.0);
          var gland = clamp((lobe1 * 0.65 + lobe2 * 0.55) * (0.62 + 0.38 * ripple), 0, 1);
          val = Math.max(val, 0.24 + gland * 0.40);

          /* Primary high-contrast dense lesion (~1558 m/s) */
          var dl = Math.hypot((u - 0.19) / 0.125, (v + 0.14) / 0.105);
          if (dl < 1.35) {
            var lesionMask = 1 - smoothstep(0.76, 1.15, dl);
            val = lerp(val, 0.96, lesionMask);
          }

          /* Secondary smaller dense inclusion (~1546 m/s) */
          var ds = Math.hypot((u + 0.22) / 0.085, (v - 0.17) / 0.075);
          if (ds < 1.3) {
            var secMask = 1 - smoothstep(0.74, 1.16, ds);
            val = lerp(val, 0.80, secMask);
          }

          /* Low-speed fatty pocket (~1489 m/s) */
          var dc = Math.hypot((u + 0.06) / 0.10, (v + 0.24) / 0.085);
          if (dc < 1.25) {
            var cystMask = 1 - smoothstep(0.72, 1.15, dc);
            val = lerp(val, 0.14, cystMask);
          }

          /* Subtle acoustic texture */
          val += (rng() - 0.5) * 0.018;
        } else {
          /* Soft transition across breast-water boundary */
          var outer = smoothstep(0.0, 0.025, r - breastR);
          val = lerp(0.42, 0.08, outer);
        }

        fine[idx] = clamp(val, 0.02, 1.0);

        /* Straight-ray refraction mismatch halo around high-contrast inclusion */
        var dr = Math.hypot(u - 0.19, v + 0.14);
        var halo = Math.sin(dr * 28) * Math.exp(-dr * 4.5) * 0.14;
        var edgeArtifact = Math.exp(-Math.pow((r - breastR) / 0.06, 2)) * 0.10 * Math.cos(theta * 6);
        refraction[idx] = halo + edgeArtifact;
      }
    }

    var coarse = blurGrid(fine, n, 6);
    var off = document.createElement('canvas');
    off.width = n;
    off.height = n;
    CACHE.usct = {
      n: n,
      fine: fine,
      coarse: coarse,
      refraction: refraction,
      offCanvas: off,
      offCtx: off.getContext('2d'),
      imgData: off.getContext('2d').createImageData(n, n)
    };
    return CACHE.usct;
  }

  function getCtBuffers() {
    if (CACHE.ct) return CACHE.ct;
    var n = 192;
    var fine = new Float32Array(n * n);
    var streaks = new Float32Array(n * n);
    var rng = mulberry32(60362010);

    /* 60-view parallel-beam projection angles matching LoDoPaB-CT sparse60 */
    var angles = [];
    for (var k = 0; k < 60; k++) {
      var a = (k * Math.PI) / 60;
      angles.push({ c: Math.cos(a), s: Math.sin(a) });
    }

    /* High-contrast anatomical scatterers (vertebra, sternum, ribs, trachea wall) driving FBP radial streaks */
    var streakSources = [
      { x: 0.0,   y: 0.30,  w: 0.055, amp: 1.15 },  /* posterior vertebral body */
      { x: 0.0,   y: -0.45, w: 0.042, amp: 0.90 },  /* anterior sternum */
      { x: -0.52, y: -0.10, w: 0.032, amp: 0.72 },  /* left lateral rib */
      { x: 0.52,  y: -0.10, w: 0.032, amp: 0.72 },  /* right lateral rib */
      { x: -0.42, y: 0.24,  w: 0.034, amp: 0.78 },  /* left posterior rib */
      { x: 0.42,  y: 0.24,  w: 0.034, amp: 0.78 },  /* right posterior rib */
      { x: 0.0,   y: -0.13, w: 0.048, amp: -0.68 }  /* central trachea air-wall edge */
    ];

    /* Bilateral rib cross-section nodes tracing the outer thoracic cage */
    var ribNodes = [
      { x: -0.34, y: -0.39, rx: 0.052, ry: 0.022, ang: -0.52 },
      { x: 0.34,  y: -0.39, rx: 0.052, ry: 0.022, ang: 0.52 },
      { x: -0.53, y: -0.22, rx: 0.046, ry: 0.021, ang: -1.08 },
      { x: 0.53,  y: -0.22, rx: 0.046, ry: 0.021, ang: 1.08 },
      { x: -0.60, y: 0.02,  rx: 0.046, ry: 0.021, ang: -1.55 },
      { x: 0.60,  y: 0.02,  rx: 0.046, ry: 0.021, ang: 1.55 },
      { x: -0.53, y: 0.24,  rx: 0.050, ry: 0.022, ang: 1.05 },
      { x: 0.53,  y: 0.24,  rx: 0.050, ry: 0.022, ang: -1.05 },
      { x: -0.35, y: 0.38,  rx: 0.054, ry: 0.023, ang: 0.46 },
      { x: 0.35,  y: 0.38,  rx: 0.054, ry: 0.023, ang: -0.46 },
      { x: -0.17, y: 0.41,  rx: 0.044, ry: 0.021, ang: 0.18 },
      { x: 0.17,  y: 0.41,  rx: 0.044, ry: 0.021, ang: -0.18 }
    ];

    for (var yi = 0; yi < n; yi++) {
      var v = (yi / (n - 1)) * 2 - 1;
      for (var xi = 0; xi < n; xi++) {
        var u = (xi / (n - 1)) * 2 - 1;
        var r = Math.hypot(u, v);
        var idx = yi * n + xi;

        if (r > 0.90) {
          fine[idx] = 0.02;
          streaks[idx] = 0.0;
          continue;
        }

        /* Air surrounding supine patient torso */
        var val = 0.03;

        /* Supine thoracic body contour (slightly flattened posteriorly on CT table) */
        var postFlat = v > 0.32 ? (v - 0.32) * 0.42 : 0;
        var torsoD = Math.hypot(u / 0.74, (v + postFlat * 0.35) / 0.57);
        var chestMuscle = Math.hypot(u / 0.66, (v + postFlat * 0.25) / 0.50);

        if (torsoD < 1.05) {
          var bodyMask = 1 - smoothstep(0.95, 1.04, torsoD);
          /* Subcutaneous chest wall fat/skin (~0.42) + pectoral/dorsal soft tissue (~0.56) */
          var tissueVal = lerp(0.42, 0.56, 1 - smoothstep(0.86, 1.0, chestMuscle));
          /* Subtle anterior-posterior shading variation */
          tissueVal += 0.03 * Math.cos(u * 4.2) * Math.sin(v * 3.8);
          val = lerp(val, tissueVal, bodyMask);
        }

        /* Bilateral dark lung fields (left slightly smaller anteriorly due to cardiac notch) */
        var lu = (u + 0.305) / 0.245;
        var lv = (v + 0.015) / 0.345;
        /* Medial concave curve around mediastinum */
        var lMedialShift = u > -0.22 ? Math.pow((u + 0.22) * 2.1, 2) * 0.14 : 0;
        var leftLungD = Math.hypot(lu + lMedialShift, lv + 0.08 * Math.sin(lu * 2.1));

        var ru = (u - 0.315) / 0.235;
        var rv = (v - 0.010) / 0.335;
        var rMedialShift = u < 0.24 ? Math.pow((0.24 - u) * 2.2, 2) * 0.16 : 0;
        var rightLungD = Math.hypot(ru - rMedialShift, rv + 0.07 * Math.sin(ru * 2.1));

        var lungD = Math.min(leftLungD, rightLungD);
        if (lungD < 1.06 && torsoD < 0.94) {
          var lungMask = 1 - smoothstep(0.88, 1.04, lungD);
          /* Dark air-filled parenchyma (~0.09..0.14) */
          var lungVal = 0.095 + 0.025 * Math.sin(u * 14.0 + v * 11.0);

          /* Fine branching pulmonary vessels radiating from bilateral hila */
          var hx = u < 0 ? -0.15 : 0.15;
          var hy = 0.02;
          var dxH = u - hx;
          var dyH = v - hy;
          var radH = Math.hypot(dxH, dyH);
          var angH = Math.atan2(dyH, dxH);
          var branchWave = Math.pow(0.5 + 0.5 * Math.cos(angH * 7.0 + radH * 9.5), 6.0);
          var subBranch = Math.pow(0.5 + 0.5 * Math.cos(angH * 13.0 - radH * 15.0), 8.0);
          var vessel = (branchWave * 0.22 + subBranch * 0.13) * Math.exp(-radH * 3.1) * smoothstep(0.03, 0.12, radH);
          lungVal += vessel;

          val = lerp(val, lungVal, lungMask);
        }

        /* Central mediastinum & cardiac silhouette (mid-high soft tissue ~0.60, shifts slightly right on axial slice) */
        var heartD = Math.hypot((u - 0.055) / 0.21, (v + 0.15) / 0.20);
        if (heartD < 1.06) {
          var hMask = 1 - smoothstep(0.84, 1.05, heartD);
          val = lerp(val, 0.62, hMask * 0.92);
        }

        /* Descending aorta (bright circular vessel anterior-left of vertebra) */
        var aortaD = Math.hypot(u - 0.09, v - 0.15) / 0.058;
        if (aortaD < 1.15) {
          val = lerp(val, 0.68, 1 - smoothstep(0.75, 1.12, aortaD));
        }

        /* Central circular trachea air hole + crisp cartilaginous ring */
        var trachD = Math.hypot(u, v + 0.13);
        if (trachD < 0.095) {
          /* Bright tracheal ring at r = 0.068..0.088 */
          var ring = Math.exp(-Math.pow((trachD - 0.072) / 0.015, 2));
          val = Math.max(val, 0.72 * ring);
          /* Dark air lumen at r < 0.062 */
          if (trachD < 0.068) {
            val = lerp(val, 0.025, 1 - smoothstep(0.048, 0.066, trachD));
          }
        }

        /* Anterior sternum (compact high-attenuation bone bar at top-center) */
        var sternD = Math.hypot(u / 0.115, (v + 0.455) / 0.034);
        if (sternD < 1.18) {
          var sMask = 1 - smoothstep(0.76, 1.15, sternD);
          var sternBone = lerp(0.92, 0.78, smoothstep(0.0, 0.65, 1 - sternD));
          val = lerp(val, sternBone, sMask);
        }

        /* Posterior vertebral body + cortical rim + dark spinal canal + spinous process */
        var vertBodyD = Math.hypot(u / 0.115, (v - 0.255) / 0.090);
        if (vertBodyD < 1.12) {
          var vMask = 1 - smoothstep(0.80, 1.10, vertBodyD);
          var vBone = vertBodyD > 0.68 ? 0.96 : 0.78;
          val = lerp(val, vBone, vMask);
        }
        /* Vertebral neural arch & spinous process */
        var spinousD = Math.hypot(u / 0.030, (v - 0.425) / 0.085);
        if (spinousD < 1.15) {
          val = lerp(val, 0.92, 1 - smoothstep(0.74, 1.12, spinousD));
        }
        var archL = Math.hypot((u + 0.075) / 0.055, (v - 0.355) / 0.032);
        var archR = Math.hypot((u - 0.075) / 0.055, (v - 0.355) / 0.032);
        var archMin = Math.min(archL, archR);
        if (archMin < 1.15) {
          val = lerp(val, 0.90, 1 - smoothstep(0.74, 1.12, archMin));
        }
        /* Spinal canal (darker central foramen posterior to vertebral body) */
        var canalD = Math.hypot(u / 0.044, (v - 0.355) / 0.038);
        if (canalD < 1.12) {
          val = lerp(val, 0.30, 1 - smoothstep(0.72, 1.08, canalD));
        }

        /* Bilateral curved cortical rib cross-sections along chest wall */
        for (var ri = 0; ri < ribNodes.length; ri++) {
          var rn = ribNodes[ri];
          var ca = Math.cos(rn.ang);
          var sa = Math.sin(rn.ang);
          var dxR = u - rn.x;
          var dyR = v - rn.y;
          var lx = dxR * ca - dyR * sa;
          var ly = dxR * sa + dyR * ca;
          var rd = Math.hypot(lx / rn.rx, ly / rn.ry);
          if (rd < 1.18) {
            val = Math.max(val, lerp(val, 0.93, 1 - smoothstep(0.72, 1.15, rd)));
          }
        }

        /* Subtle micro-texture */
        val += (rng() - 0.5) * 0.010;
        fine[idx] = clamp(val, 0.01, 1.0);

        /* 60-view parallel-beam FBP radial streak artifacts + 1% projection noise */
        var st = 0;
        for (var ai = 0; ai < angles.length; ai++) {
          var cs = angles[ai].c;
          var sn = angles[ai].s;
          /* Only sum alternating high-frequency angular rays to produce crisp 60-view starburst rays */
          if ((ai & 1) === 0) {
            for (var pi = 0; pi < streakSources.length; pi++) {
              var pc = streakSources[pi];
              var proj = (u - pc.x) * cs + (v - pc.y) * sn;
              var ridge = Math.exp(-(proj * proj) / (2 * pc.w * pc.w * 0.16));
              st += pc.amp * ridge;
            }
          }
          var sRim = u * cs + v * sn;
          var rimDist = Math.abs(Math.abs(sRim) - 0.64);
          st += 0.24 * Math.exp(-(rimDist * rimDist) / 0.00045);
        }
        st = (st / 10.2) - 0.14 + (rng() - 0.5) * 0.30;
        streaks[idx] = st;
      }
    }

    var blurred = blurGrid(fine, n, 3);
    var off = document.createElement('canvas');
    off.width = n;
    off.height = n;
    CACHE.ct = {
      n: n,
      fine: fine,
      blurred: blurred,
      streaks: streaks,
      offCanvas: off,
      offCtx: off.getContext('2d'),
      imgData: off.getContext('2d').createImageData(n, n)
    };
    return CACHE.ct;
  }

  /* Deterministic unstructured P1 triangular FEM mesh covering unit disk */
  function getEitMesh() {
    if (CACHE.eitMesh) return CACHE.eitMesh;
    var rng = mulberry32(416164);
    var ringSpec = [
      { r: 0.0,  count: 1  },
      { r: 0.18, count: 7  },
      { r: 0.35, count: 14 },
      { r: 0.52, count: 21 },
      { r: 0.69, count: 28 },
      { r: 0.85, count: 35 },
      { r: 1.00, count: 44 }
    ];

    var rings = [];
    var nodes = [];

    for (var ri = 0; ri < ringSpec.length; ri++) {
      var spec = ringSpec[ri];
      var ringIndices = [];
      if (spec.count === 1) {
        ringIndices.push(nodes.length);
        nodes.push({ x: 0.012, y: -0.008, angle: 0 });
      } else {
        var phaseOffset = (ri % 2) * (Math.PI / spec.count);
        for (var j = 0; j < spec.count; j++) {
          var baseA = (j / spec.count) * Math.PI * 2 + phaseOffset;
          var isBoundary = (ri === ringSpec.length - 1);
          var jitterA = isBoundary ? 0 : (rng() - 0.5) * (0.42 / spec.count) * Math.PI * 2;
          var jitterR = isBoundary ? 0 : (rng() - 0.5) * 0.042;
          var ang = baseA + jitterA;
          var rad = clamp(spec.r + jitterR, 0.08, 0.96);
          if (isBoundary) rad = 1.0;
          ringIndices.push(nodes.length);
          nodes.push({
            x: rad * Math.cos(ang),
            y: rad * Math.sin(ang),
            angle: ((ang % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2)
          });
        }
        ringIndices.sort(function (ia, ib) {
          return nodes[ia].angle - nodes[ib].angle;
        });
      }
      rings.push(ringIndices);
    }

    var triangles = [];
    var cIdx = rings[0][0];
    var r1 = rings[1];
    for (var m = 0; m < r1.length; m++) {
      triangles.push([cIdx, r1[m], r1[(m + 1) % r1.length]]);
    }

    for (var k = 1; k < rings.length - 1; k++) {
      var inner = rings[k];
      var outer = rings[k + 1];
      var ni = inner.length;
      var no = outer.length;
      var i = 0;
      var o = 0;

      var bestO = 0;
      var bestDiff = 10;
      var a0 = nodes[inner[0]].angle;
      for (var s = 0; s < no; s++) {
        var diff = Math.abs(nodes[outer[s]].angle - a0);
        diff = Math.min(diff, Math.PI * 2 - diff);
        if (diff < bestDiff) {
          bestDiff = diff;
          bestO = s;
        }
      }

      var innerSeq = [];
      var outerSeq = [];
      for (var ii = 0; ii <= ni; ii++) innerSeq.push(inner[ii % ni]);
      for (var oo = 0; oo <= no; oo++) outerSeq.push(outer[(bestO + oo) % no]);

      while (i < ni || o < no) {
        if (i === ni) {
          triangles.push([innerSeq[i], outerSeq[o], outerSeq[o + 1]]);
          o++;
        } else if (o === no) {
          triangles.push([innerSeq[i], outerSeq[o], innerSeq[i + 1]]);
          i++;
        } else {
          var fracI = (i + 0.5) / ni;
          var fracO = (o + 0.5) / no;
          if (fracI < fracO) {
            triangles.push([innerSeq[i], outerSeq[o], innerSeq[i + 1]]);
            i++;
          } else {
            triangles.push([innerSeq[i], outerSeq[o], outerSeq[o + 1]]);
            o++;
          }
        }
      }
    }

    var tris = triangles.map(function (t) {
      var a = nodes[t[0]];
      var b = nodes[t[1]];
      var c = nodes[t[2]];
      var cx = (a.x + b.x + c.x) / 3;
      var cy = (a.y + b.y + c.y) / 3;
      return {
        a: t[0],
        b: t[1],
        c: t[2],
        cx: cx,
        cy: cy,
        cr: Math.hypot(cx, cy),
        ca: Math.atan2(cy, cx)
      };
    });

    CACHE.eitMesh = { nodes: nodes, triangles: tris };
    return CACHE.eitMesh;
  }

  /* =========================================================================
   * 2. Shared Canvas Helpers (Scale Bar & Crisp Typography)
   * ========================================================================= */
  var FONT_SANS = '"IBM Plex Sans", "Inter", "Noto Sans SC", system-ui, sans-serif';
  var FONT_MONO = '"IBM Plex Mono", ui-monospace, Menlo, Consolas, monospace';

  function drawScaleBar(ctx, x, y, w, h, stops, leftLabel, rightLabel) {
    var grad = ctx.createLinearGradient(x, 0, x + w, 0);
    for (var i = 0; i < stops.length; i++) {
      var s = stops[i];
      grad.addColorStop(s.t, 'rgb(' + s.r + ',' + s.g + ',' + s.b + ')');
    }
    ctx.save();
    ctx.fillStyle = grad;
    ctx.fillRect(x, y, w, h);
    ctx.strokeStyle = PALETTE.axisLine;
    ctx.lineWidth = 0.8;
    ctx.strokeRect(x + 0.4, y + 0.4, w - 0.8, h - 0.8);

    ctx.fillStyle = PALETTE.inkMuted;
    ctx.font = '500 10px ' + FONT_MONO;
    ctx.textBaseline = 'top';
    ctx.textAlign = 'left';
    ctx.fillText(leftLabel, x, y + h + 3);
    ctx.textAlign = 'right';
    ctx.fillText(rightLabel, x + w, y + h + 3);
    ctx.restore();
  }

  /* =========================================================================
   * 3. renderPhantomCanvas(canvas, caseId, progress, lang, opts)
   * ========================================================================= */
  function renderPhantomCanvas(canvas, caseId, progress, lang, opts) {
    if (!canvas || typeof canvas.getContext !== 'function') return;

    var isZh = lang === 'zh';
    var o = opts || {};
    var p = clamp(typeof progress === 'number' && !isNaN(progress) ? progress : 1, 0, 1);
    var dpr = Math.min(global.devicePixelRatio || 1, 2.5);

    var rect = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : null;
    var cssW = (rect && rect.width > 40) ? rect.width : (canvas.clientWidth || parseInt(canvas.getAttribute('width'), 10) || 320);
    var cssH = (rect && rect.height > 40) ? rect.height : (canvas.clientHeight || parseInt(canvas.getAttribute('height'), 10) || 156);

    var targetW = Math.round(cssW * dpr);
    var targetH = Math.round(cssH * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }

    var ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    ctx.fillStyle = PALETTE.paper;
    ctx.fillRect(0, 0, cssW, cssH);

    var topPad = 4;
    var bottomPad = 21;
    var availH = Math.max(88, cssH - topPad - bottomPad);
    var availW = Math.max(96, cssW - 12);
    var radius = Math.floor(Math.min(availW, availH) * 0.475);
    var cx = cssW * 0.5;
    var cy = topPad + availH * 0.5;

    if (caseId === 'ct') {
      drawCtCase(ctx, cssW, cssH, cx, cy, radius, p, isZh, o.ctMethod || null);
    } else if (caseId === 'eit') {
      drawEitCase(ctx, cssW, cssH, cx, cy, radius, p, isZh);
    } else {
      drawUsctCase(ctx, cssW, cssH, cx, cy, radius, p, isZh);
    }
  }

  function drawUsctCase(ctx, w, h, cx, cy, radius, p, isZh) {
    var buf = getUsctBuffers();
    var n = buf.n;
    var data = buf.imgData.data;
    var sharp = smoothstep(0.0, 1.0, p);
    var refAmp = Math.pow(1 - sharp, 1.4);

    for (var i = 0; i < n * n; i++) {
      var v = lerp(buf.coarse[i], buf.fine[i], sharp) + buf.refraction[i] * refAmp;
      var rgb = evalSequentialRGB(v);
      var o = i * 4;
      data[o] = rgb[0];
      data[o + 1] = rgb[1];
      data[o + 2] = rgb[2];
      data[o + 3] = 255;
    }
    buf.offCtx.putImageData(buf.imgData, 0, 0);

    /* Clipped circular reconstruction aperture */
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
    ctx.clip();
    var imgSpan = radius / 0.89;
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(buf.offCanvas, cx - imgSpan, cy - imgSpan, imgSpan * 2, imgSpan * 2);

    /* Foreground tissue boundary dashed contour */
    ctx.beginPath();
    for (var s = 0; s <= 72; s++) {
      var th = (s / 72) * Math.PI * 2;
      var br = (0.62 + 0.036 * Math.cos(2 * th - 0.55) + 0.022 * Math.sin(3 * th + 0.35)) * imgSpan;
      var bx = cx + Math.cos(th) * br;
      var by = cy + Math.sin(th) * br;
      if (s === 0) ctx.moveTo(bx, by);
      else ctx.lineTo(bx, by);
    }
    ctx.closePath();
    ctx.strokeStyle = 'rgba(23, 105, 76, ' + (0.28 + 0.30 * sharp).toFixed(2) + ')';
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();

    /* Outer transducer ring + 64 acoustic element ticks */
    ctx.save();
    ctx.strokeStyle = PALETTE.axisLine;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
    ctx.stroke();

    ctx.strokeStyle = 'rgba(23, 105, 76, 0.38)';
    ctx.lineWidth = 1;
    for (var t = 0; t < 64; t++) {
      var ang = (t / 64) * Math.PI * 2;
      var tickLen = (t % 8 === 0) ? 4 : 2;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(ang) * (radius + 0.8), cy + Math.sin(ang) * (radius + 0.8));
      ctx.lineTo(cx + Math.cos(ang) * (radius + tickLen), cy + Math.sin(ang) * (radius + tickLen));
      ctx.stroke();
    }
    ctx.restore();

    /* Side-margin region callouts (sit cleanly in open whitespace beside circle) */
    var sideSpace = cx - radius;
    if (sideSpace >= 50 && p > 0.25) {
      var alpha = smoothstep(0.25, 0.70, p);
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.font = '500 10px ' + FONT_SANS;
      ctx.lineWidth = 0.85;

      /* Right margin: Foreground tissue */
      var fx = cx + radius * 0.42;
      var fy = cy - radius * 0.22;
      var elbowX = cx + radius + 9;
      var elbowY = cy - radius * 0.44;
      ctx.strokeStyle = 'rgba(23, 105, 76, 0.55)';
      ctx.beginPath();
      ctx.moveTo(fx, fy);
      ctx.lineTo(elbowX, elbowY);
      ctx.lineTo(w - 4, elbowY);
      ctx.stroke();

      ctx.fillStyle = PALETTE.forest;
      ctx.beginPath();
      ctx.arc(fx, fy, 2.2, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = PALETTE.ink;
      ctx.textAlign = 'right';
      ctx.textBaseline = 'bottom';
      ctx.fillText(isZh ? '前景组织' : 'Foreground', w - 4, elbowY - 2);
      ctx.fillStyle = PALETTE.inkMuted;
      ctx.textBaseline = 'top';
      ctx.fillText(isZh ? '评估区' : 'tissue', w - 4, elbowY + 2);

      /* Left margin: Background water */
      var wx = cx - radius * 0.80;
      var wy = cy + radius * 0.22;
      var wElbowX = cx - radius - 9;
      var wElbowY = cy + radius * 0.34;
      ctx.strokeStyle = 'rgba(92, 104, 97, 0.5)';
      ctx.beginPath();
      ctx.moveTo(wx, wy);
      ctx.lineTo(wElbowX, wElbowY);
      ctx.lineTo(4, wElbowY);
      ctx.stroke();

      ctx.fillStyle = PALETTE.inkMuted;
      ctx.beginPath();
      ctx.arc(wx, wy, 2.0, 0, Math.PI * 2);
      ctx.fill();

      ctx.textAlign = 'left';
      ctx.textBaseline = 'bottom';
      ctx.fillStyle = PALETTE.ink;
      ctx.fillText(isZh ? '背景水' : 'Water', 4, wElbowY - 2);
      ctx.restore();
    }

    var barW = Math.min(204, w - 16);
    var barX = (w - barW) * 0.5;
    var barY = h - 19;
    drawScaleBar(ctx, barX, barY, barW, 5.5, SEQ_STOPS, '1480 m/s', '1560 m/s');
  }

  function drawCtCase(ctx, w, h, cx, cy, radius, p, isZh, ctMethod) {
    var buf = getCtBuffers();
    var n = buf.n;
    var data = buf.imgData.data;
    /* ctMethod === 'fbp' freezes authentic 60-view FBP streaking (16.54 dB);
     * ctMethod === 'tvfista' shows clean converged TV-FISTA (30.24 dB, SSIM 0.6873);
     * null follows live accelerated iteration progress 0 -> 1.
     */
    var effP = ctMethod === 'fbp' ? 0.04 : (ctMethod === 'tvfista' ? 1.0 : p);
    var sharp = smoothstep(0.0, 1.0, effP);
    var streakWeight = Math.pow(1 - sharp, 1.45) * 0.52;

    for (var i = 0; i < n * n; i++) {
      var v = lerp(buf.blurred[i], buf.fine[i], sharp) + buf.streaks[i] * streakWeight;
      var rgb = evalCtRGB(v);
      var o = i * 4;
      data[o] = rgb[0];
      data[o + 1] = rgb[1];
      data[o + 2] = rgb[2];
      data[o + 3] = 255;
    }
    buf.offCtx.putImageData(buf.imgData, 0, 0);

    var plotCx = cx;

    /* Clipped circular FOV aperture showing axial thoracic lung slice */
    ctx.save();
    ctx.beginPath();
    ctx.arc(plotCx, cy, radius, 0, Math.PI * 2);
    ctx.clip();
    var imgSpan = radius / 0.88;
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(buf.offCanvas, plotCx - imgSpan, cy - imgSpan, imgSpan * 2, imgSpan * 2);
    ctx.restore();

    /* Subtle circular FOV ring + 60-view parallel-beam angular gantry ticks */
    ctx.save();
    ctx.strokeStyle = PALETTE.axisLine;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(plotCx, cy, radius, 0, Math.PI * 2);
    ctx.stroke();

    ctx.strokeStyle = 'rgba(23, 105, 76, 0.34)';
    ctx.lineWidth = 0.85;
    for (var k = 0; k < 60; k++) {
      var a = (k / 60) * Math.PI * 2;
      var tLen = (k % 10 === 0) ? 3.5 : 1.8;
      ctx.beginPath();
      ctx.moveTo(plotCx + Math.cos(a) * (radius + 0.8), cy + Math.sin(a) * (radius + 0.8));
      ctx.lineTo(plotCx + Math.cos(a) * (radius + tLen), cy + Math.sin(a) * (radius + tLen));
      ctx.stroke();
    }
    ctx.restore();

    /* Quiet side-margin metric callout (zero occlusion over circular CT FOV) */
    var sideSpace = plotCx - radius;
    if (sideSpace >= 58) {
      ctx.save();
      var isFbp = ctMethod === 'fbp' || (ctMethod === null && effP < 0.20);
      var tagTop = isFbp ? 'FBP' : (effP >= 0.96 || ctMethod === 'tvfista' ? 'TV-FISTA' : 'TV-FISTA');
      var psnrVal = isFbp ? '16.54 dB' : (lerp(16.54, 30.24, sharp).toFixed(2) + ' dB');
      var ssimVal = isFbp ? '0.3981' : lerp(0.3981, 0.6873, sharp).toFixed(4);

      /* Left margin: active method + PSNR */
      ctx.textAlign = 'left';
      ctx.textBaseline = 'top';
      ctx.fillStyle = isFbp ? PALETTE.inkMuted : PALETTE.forest;
      ctx.font = '600 9.5px ' + FONT_MONO;
      ctx.fillText(tagTop, 4, cy - 22);
      ctx.fillStyle = PALETTE.ink;
      ctx.font = '600 10.5px ' + FONT_MONO;
      ctx.fillText(psnrVal, 4, cy - 8);
      ctx.fillStyle = PALETTE.inkMuted;
      ctx.font = '500 9px ' + FONT_MONO;
      ctx.fillText('PSNR', 4, cy + 7);

      /* Right margin: SSIM + 60-view badge */
      ctx.textAlign = 'right';
      ctx.fillStyle = PALETTE.inkMuted;
      ctx.font = '500 9px ' + FONT_MONO;
      ctx.fillText('60 views', w - 4, cy - 22);
      ctx.fillStyle = isFbp ? PALETTE.inkMuted : PALETTE.forest;
      ctx.font = '600 10.5px ' + FONT_MONO;
      ctx.fillText(ssimVal, w - 4, cy - 8);
      ctx.fillStyle = PALETTE.inkMuted;
      ctx.font = '500 9px ' + FONT_MONO;
      ctx.fillText('SSIM', w - 4, cy + 7);
      ctx.restore();
    }

    var barW = Math.min(204, w - 16);
    var barX = (w - barW) * 0.5;
    var barY = h - 17;
    drawScaleBar(ctx, barX, barY, barW, 4.8, CT_STOPS, isZh ? '0.0 空气/肺野' : '0.0 air/lung', isZh ? '1.0 骨皮质 μ' : '1.0 bone μ');
  }

  function drawEitCase(ctx, w, h, cx, cy, radius, p, isZh) {
    var mesh = getEitMesh();
    var sharp = smoothstep(0.0, 1.0, p);

    /* Balanced tank radius so E1 and E9 clear top edge & bottom scale bar cleanly */
    var tankR = Math.floor(radius * 0.80);
    var tankCy = cy;

    var sigmaSpread = lerp(0.42, 0.20, sharp);
    var ampScale = lerp(0.56, 1.0, sharp);
    var boundaryRing = (1 - sharp) * 0.14;

    ctx.save();
    for (var ti = 0; ti < mesh.triangles.length; ti++) {
      var tr = mesh.triangles[ti];
      var a = mesh.nodes[tr.a];
      var b = mesh.nodes[tr.b];
      var c = mesh.nodes[tr.c];

      var dCond = Math.hypot(tr.cx - 0.34, tr.cy + 0.21);
      var dRes = Math.hypot(tr.cx + 0.33, tr.cy - 0.24);

      var condBump = Math.exp(-(dCond * dCond) / (2 * sigmaSpread * sigmaSpread)) * 0.48 * ampScale;
      var resDip = Math.exp(-(dRes * dRes) / (2 * sigmaSpread * sigmaSpread)) * 0.45 * ampScale;
      var edgeBias = boundaryRing * Math.pow(tr.cr, 3.2) * Math.cos(tr.ca * 16);

      var condVal = clamp(0.50 + condBump - resDip + edgeBias, 0.02, 0.98);
      var rgb = evalDivergingRGB(condVal);

      ctx.beginPath();
      ctx.moveTo(cx + a.x * tankR, tankCy + a.y * tankR);
      ctx.lineTo(cx + b.x * tankR, tankCy + b.y * tankR);
      ctx.lineTo(cx + c.x * tankR, tankCy + c.y * tankR);
      ctx.closePath();

      ctx.fillStyle = rgbCss(rgb);
      ctx.fill();
      ctx.strokeStyle = 'rgba(30, 39, 35, 0.13)';
      ctx.lineWidth = 0.5;
      ctx.stroke();
    }

    /* Circular tank wall */
    ctx.strokeStyle = PALETTE.inkMuted;
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.arc(cx, tankCy, tankR, 0, Math.PI * 2);
    ctx.stroke();

    /* 16 perimeter KIT4 electrode contact pads */
    var elecSpan = (Math.PI * 2) / 36;
    ctx.strokeStyle = PALETTE.forestDeep;
    ctx.lineWidth = 3.0;
    ctx.lineCap = 'butt';
    for (var e = 0; e < 16; e++) {
      var ang = -Math.PI / 2 + (e / 16) * Math.PI * 2;
      ctx.beginPath();
      ctx.arc(cx, tankCy, tankR + 1.3, ang - elecSpan * 0.5, ang + elecSpan * 0.5);
      ctx.stroke();
    }

    /* Cardinal electrode indices with balanced clearance from top & bottom scale bar */
    ctx.fillStyle = PALETTE.inkMuted;
    ctx.font = '500 9.5px ' + FONT_MONO;
    var cardinals = [
      { idx: 0,  label: 'E1',  dx: 0,  dy: -4, align: 'center', base: 'bottom' },
      { idx: 4,  label: 'E5',  dx: 6,  dy: 0,  align: 'left',   base: 'middle' },
      { idx: 8,  label: 'E9',  dx: 0,  dy: 4,  align: 'center', base: 'top'    },
      { idx: 12, label: 'E13', dx: -6, dy: 0,  align: 'right',  base: 'middle' }
    ];
    for (var ci = 0; ci < cardinals.length; ci++) {
      var cd = cardinals[ci];
      var ca = -Math.PI / 2 + (cd.idx / 16) * Math.PI * 2;
      var ex = cx + Math.cos(ca) * (tankR + 2) + cd.dx;
      var ey = tankCy + Math.sin(ca) * (tankR + 2) + cd.dy;
      ctx.textAlign = cd.align;
      ctx.textBaseline = cd.base;
      ctx.fillText(cd.label, ex, ey);
    }
    ctx.restore();

    var barW = Math.min(204, w - 16);
    var barX = (w - barW) * 0.5;
    var barY = h - 19;
    drawScaleBar(
      ctx,
      barX,
      barY,
      barW,
      5.5,
      DIV_STOPS,
      isZh ? '低 σ (阻性)' : 'Low σ (resistive)',
      isZh ? '高 σ [S/m]' : 'High σ [S/m]'
    );
  }

  /* =========================================================================
   * 4. SVG Convergence Trajectory Chart Renderer
   * ========================================================================= */
  function createSvgEl(tag, attrs, textContent) {
    var el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k) && attrs[k] !== undefined && attrs[k] !== null) {
          el.setAttribute(k, String(attrs[k]));
        }
      }
    }
    if (textContent !== undefined && textContent !== null) {
      el.textContent = String(textContent);
    }
    return el;
  }

  function resolveTrajectoryData(caseId, domainKey) {
    var store = global.CIRA_DATA && global.CIRA_DATA.cases ? global.CIRA_DATA.cases[caseId] : null;
    if (!store || !store.trajectories) return null;
    var domains = store.trajectories.domains || {};
    var key = domainKey && domains[domainKey] ? domainKey : store.trajectories.defaultDomain;
    return {
      caseData: store,
      domainKey: key,
      domain: domains[key] || null
    };
  }

  function buildClippedPolylinePoints(values, maxSteps, progress, mapX, mapY, seriesEndStep) {
    var count = values.length;
    if (count === 0) return [];
    if (count === 1) {
      return [{ x: mapX(0), y: mapY(values[0]), val: values[0], step: 0 }];
    }

    var sEnd = seriesEndStep && seriesEndStep > 0 ? Math.min(maxSteps, seriesEndStep) : maxSteps;
    var currentStep = clamp(progress, 0, 1) * maxSteps;
    var localP = sEnd > 0 ? clamp(currentStep / sEnd, 0, 1) : 1;
    var exactIdx = localP * (count - 1);
    var fullIdx = Math.floor(exactIdx);
    var frac = exactIdx - fullIdx;
    var pts = [];

    for (var i = 0; i <= fullIdx; i++) {
      var step = (i / (count - 1)) * sEnd;
      pts.push({ x: mapX(step), y: mapY(values[i]), val: values[i], step: step });
    }

    if (frac > 0.0001 && fullIdx < count - 1) {
      var v0 = values[fullIdx];
      var v1 = values[fullIdx + 1];
      var vInterp = (v0 > 0 && v1 > 0)
        ? Math.exp(lerp(Math.log(v0), Math.log(v1), frac))
        : lerp(v0, v1, frac);
      var sInterp = ((fullIdx + frac) / (count - 1)) * sEnd;
      pts.push({ x: mapX(sInterp), y: mapY(vInterp), val: vInterp, step: sInterp });
    }
    return pts;
  }

  function pointsToSmoothPath(pts) {
    if (!pts || pts.length === 0) return '';
    if (pts.length === 1) {
      return 'M ' + pts[0].x.toFixed(2) + ' ' + pts[0].y.toFixed(2);
    }
    if (pts.length === 2) {
      return 'M ' + pts[0].x.toFixed(2) + ' ' + pts[0].y.toFixed(2) +
             ' L ' + pts[1].x.toFixed(2) + ' ' + pts[1].y.toFixed(2);
    }
    var d = ['M ' + pts[0].x.toFixed(2) + ' ' + pts[0].y.toFixed(2)];
    for (var i = 0; i < pts.length - 1; i++) {
      var p0 = pts[i > 0 ? i - 1 : i];
      var p1 = pts[i];
      var p2 = pts[i + 1];
      var p3 = pts[i + 2 < pts.length ? i + 2 : i + 1];

      var cp1x = p1.x + (p2.x - p0.x) / 6;
      var cp1y = p1.y + (p2.y - p0.y) / 6;
      var cp2x = p2.x - (p3.x - p1.x) / 6;
      var cp2y = p2.y - (p3.y - p1.y) / 6;

      var minY = Math.min(p1.y, p2.y);
      var maxY = Math.max(p1.y, p2.y);
      cp1y = clamp(cp1y, minY, maxY);
      cp2y = clamp(cp2y, minY, maxY);

      d.push(
        'C ' + cp1x.toFixed(2) + ' ' + cp1y.toFixed(2) + ', ' +
        cp2x.toFixed(2) + ' ' + cp2y.toFixed(2) + ', ' +
        p2.x.toFixed(2) + ' ' + p2.y.toFixed(2)
      );
    }
    return d.join(' ');
  }

  /* Renders crisp HTML legend rows matching site/styles/main.css (.wb-legend-row / .wb-status-pill) */
  function renderTrajectoryLegend(legendEl, caseId, opts) {
    if (!legendEl) return;
    var o = opts || {};
    var lang = o.lang === 'zh' ? 'zh' : 'en';
    var resolved = resolveTrajectoryData(caseId, o.domainKey);
    if (!resolved || !resolved.domain) return;

    var legendKey = [caseId, resolved.domainKey, lang].join('|');
    if (legendEl._ciraLegendKey === legendKey) return;
    legendEl._ciraLegendKey = legendKey;

    var series = resolved.domain.series || [];
    while (legendEl.firstChild) legendEl.removeChild(legendEl.firstChild);

    for (var i = 0; i < series.length; i++) {
      var s = series[i];
      var color = s.color || PALETTE.series[i % PALETTE.series.length];
      var dash = s.dash || '';
      var stopText = typeof s.stopBadge === 'object' ? (s.stopBadge[lang] || s.stopBadge.en) : (s.stopBadge || '');
      var isConverged = s.stopKind === 'converged';

      var row = document.createElement('div');
      row.className = 'wb-legend-row';
      row.setAttribute('data-stop-kind', s.stopKind || 'converged');

      var left = document.createElement('span');
      left.className = 'wb-legend-left';

      var swSvg = createSvgEl('svg', {
        class: 'wb-legend-swatch',
        width: 16,
        height: 8,
        viewBox: '0 0 16 8',
        'aria-hidden': 'true'
      });
      swSvg.style.height = '8px';
      swSvg.appendChild(createSvgEl('line', {
        x1: 1, y1: 4, x2: 15, y2: 4,
        stroke: color,
        'stroke-width': 2.2,
        'stroke-linecap': 'round',
        'stroke-dasharray': dash || null
      }));

      var nameEl = document.createElement('span');
      nameEl.textContent = typeof s.label === 'object' ? (s.label[lang] || s.label.en) : s.label;

      left.appendChild(swSvg);
      left.appendChild(nameEl);

      var badge = document.createElement('span');
      badge.className = 'wb-status-pill' + (isConverged ? ' is-converged' : '');
      badge.textContent = stopText;

      row.appendChild(left);
      row.appendChild(badge);
      legendEl.appendChild(row);
    }
  }

  /* renderTrajectoryChart(svgEl, caseId, opts)
   * opts = { lang, scale: 'log'|'linear', domainKey, progress, legendEl, inlineLegend }
   */
  function renderTrajectoryChart(svgEl, caseId, opts) {
    if (!svgEl) return null;
    var o = opts || {};
    var lang = o.lang === 'zh' ? 'zh' : 'en';
    var scale = o.scale === 'linear' ? 'linear' : 'log';
    var progress = clamp(typeof o.progress === 'number' && !isNaN(o.progress) ? o.progress : 1, 0, 1);

    var resolved = resolveTrajectoryData(caseId, o.domainKey);
    if (!resolved || !resolved.domain) return null;

    var domain = resolved.domain;
    var series = domain.series || [];
    var maxSteps = domain.maxSteps || 40;
    var domainLabel = typeof domain.axisLabel === 'object'
      ? (domain.axisLabel[lang] || domain.axisLabel.en)
      : (domain.axisLabel || '');
    var xLabel = typeof domain.xLabel === 'object'
      ? (domain.xLabel[lang] || domain.xLabel.en)
      : (domain.xLabel || (lang === 'zh' ? '迭代步' : 'Iteration'));

    /* Auto-wire sibling #wb-trajectory-legend when present unless inlineLegend explicitly requested */
    var externalLegend = o.legendEl || null;
    if (!externalLegend && o.inlineLegend !== true && typeof document !== 'undefined' && svgEl.id === 'wb-trajectory-svg') {
      externalLegend = document.getElementById('wb-trajectory-legend');
    }
    if (externalLegend) {
      renderTrajectoryLegend(externalLegend, caseId, {
        lang: lang,
        domainKey: resolved.domainKey
      });
    }
    var showInlineLegend = !externalLegend && o.inlineLegend !== false;

    /* 1:1 CSS px viewBox so 9.5px mono ticks & 10px titles render sharp without overflow */
    var svgRect = svgEl.getBoundingClientRect ? svgEl.getBoundingClientRect() : null;
    var W = (svgRect && svgRect.width > 80) ? Math.round(svgRect.width) : 316;
    var legendRows = showInlineLegend ? series.length : 0;
    var baseH = Math.max(106, Math.min(118, Math.round(W * 0.35)));
    var H = showInlineLegend ? (baseH + legendRows * 16) : baseH;
    var chartKey = [caseId, resolved.domainKey, scale, lang, W, H, showInlineLegend ? 1 : 0].join('|');

    /* Fast path: update ONLY curve <path d> and endpoint <circle> during solver rAF */
    var cached = svgEl._ciraChartState;
    if (cached && cached.key === chartKey && cached.curves.length === series.length) {
      for (var fi = 0; fi < series.length; fi++) {
        var fPts = buildClippedPolylinePoints(series[fi].values || [], cached.maxSteps, progress, cached.mapX, cached.mapY, series[fi].endStep);
        var fCurve = cached.curves[fi];
        if (fPts.length === 0) {
          fCurve.path.setAttribute('d', '');
          continue;
        }
        fCurve.path.setAttribute('d', pointsToSmoothPath(fPts));
        var fLast = fPts[fPts.length - 1];
        fCurve.dot.setAttribute('cx', fLast.x.toFixed(2));
        fCurve.dot.setAttribute('cy', fLast.y.toFixed(2));
      }
      return {
        caseId: caseId,
        domainKey: resolved.domainKey,
        scale: scale,
        progress: progress,
        seriesCount: series.length
      };
    }

    var pad = { top: 18, right: 12, bottom: showInlineLegend ? (24 + legendRows * 16) : 22, left: 36 };
    var plotW = W - pad.left - pad.right;
    var plotH = H - pad.top - pad.bottom;

    svgEl.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    svgEl.setAttribute('role', 'img');
    while (svgEl.firstChild) svgEl.removeChild(svgEl.firstChild);

    var titleText = (lang === 'zh' ? '归一化目标函数收敛轨迹：' : 'Normalized objective convergence trajectory: ') + domainLabel;
    svgEl.appendChild(createSvgEl('title', null, titleText));

    var logMin = domain.logFloor ? Math.log10(domain.logFloor) : -2.0;
    var logMax = 0.08;
    if (!domain.logFloor) {
      for (var si = 0; si < series.length; si++) {
        var vals = series[si].values || [];
        for (var vi = 0; vi < vals.length; vi++) {
          if (vals[vi] > 0 && vals[vi] < 0.01) {
            logMin = -2.5;
          }
        }
      }
    }

    function mapX(step) {
      return pad.left + clamp(step / maxSteps, 0, 1) * plotW;
    }

    function mapY(val) {
      if (scale === 'linear') {
        var normLin = clamp(val, 0, 1.04) / 1.04;
        return pad.top + (1 - normLin) * plotH;
      }
      var safeVal = Math.max(val, Math.pow(10, logMin));
      var lv = Math.log10(safeVal);
      var normLog = clamp((lv - logMin) / (logMax - logMin), 0, 1);
      return pad.top + (1 - normLog) * plotH;
    }

    var yTicks = scale === 'log'
      ? (logMin <= -4.5
          ? [
              { v: 1.0,  label: '10\u2070' },
              { v: 0.1,  label: '10\u207B\u00B9' },
              { v: 1e-3, label: '10\u207B\u00B3' },
              { v: 1e-5, label: '10\u207B\u2075' }
            ]
          : [
              { v: 1.0,  label: '10\u2070' },
              { v: 0.1,  label: '10\u207B\u00B9' },
              { v: 0.01, label: '10\u207B\u00B2' }
            ])
      : [
          { v: 1.0, label: '1.0' },
          { v: 0.5, label: '0.5' },
          { v: 0.0, label: '0.0' }
        ];

    if (scale === 'log') {
      var minorTicks = logMin <= -4.5 ? [1e-2, 1e-4] : [0.3, 0.03];
      minorTicks.forEach(function (mv) {
        var my = Math.round(mapY(mv));
        svgEl.appendChild(createSvgEl('line', {
          x1: pad.left,
          y1: my,
          x2: pad.left + plotW,
          y2: my,
          stroke: '#edf1ee',
          'stroke-width': 1,
          'shape-rendering': 'crispEdges'
        }));
      });
    }

    for (var yi = 0; yi < yTicks.length; yi++) {
      var yt = yTicks[yi];
      var py = Math.round(mapY(yt.v));
      svgEl.appendChild(createSvgEl('line', {
        x1: pad.left,
        y1: py,
        x2: pad.left + plotW,
        y2: py,
        stroke: '#edf1ee',
        'stroke-width': 1,
        'shape-rendering': 'crispEdges'
      }));
      svgEl.appendChild(createSvgEl('text', {
        x: pad.left - 5,
        y: (py + 3.5).toFixed(1),
        'text-anchor': 'end',
        fill: PALETTE.inkMuted,
        'font-family': FONT_MONO,
        'font-size': 10
      }, yt.label));
    }

    var xTicks = domain.xTicks || [0, Math.round(maxSteps * 0.25), Math.round(maxSteps * 0.5), Math.round(maxSteps * 0.75), maxSteps];
    for (var xi = 0; xi < xTicks.length; xi++) {
      var xv = xTicks[xi];
      var px = Math.round(mapX(xv));
      svgEl.appendChild(createSvgEl('line', {
        x1: px,
        y1: pad.top + plotH,
        x2: px,
        y2: pad.top + plotH + 3,
        stroke: PALETTE.axisLine,
        'stroke-width': 1,
        'shape-rendering': 'crispEdges'
      }));
      svgEl.appendChild(createSvgEl('text', {
        x: px,
        y: (pad.top + plotH + 11.5).toFixed(1),
        'text-anchor': 'middle',
        fill: PALETTE.inkMuted,
        'font-family': FONT_MONO,
        'font-size': 10
      }, String(xv)));
    }

    svgEl.appendChild(createSvgEl('line', {
      x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH,
      stroke: PALETTE.axisLine, 'stroke-width': 1, 'shape-rendering': 'crispEdges'
    }));
    svgEl.appendChild(createSvgEl('line', {
      x1: pad.left, y1: pad.top + plotH, x2: pad.left + plotW, y2: pad.top + plotH,
      stroke: PALETTE.axisLine, 'stroke-width': 1, 'shape-rendering': 'crispEdges'
    }));

    /* Top residual & observation domain headers */
    svgEl.appendChild(createSvgEl('text', {
      x: pad.left,
      y: 11,
      'text-anchor': 'start',
      fill: PALETTE.inkMuted,
      'font-family': FONT_SANS,
      'font-size': 10,
      'font-weight': 500
    }, lang === 'zh' ? '归一化目标函数' : 'Normalized objective'));

    svgEl.appendChild(createSvgEl('text', {
      x: pad.left + plotW,
      y: 11,
      'text-anchor': 'end',
      fill: PALETTE.forest,
      'font-family': FONT_MONO,
      'font-size': 9.5,
      'font-weight': 500
    }, domainLabel));

    svgEl.appendChild(createSvgEl('text', {
      x: (pad.left + plotW * 0.5).toFixed(1),
      y: (pad.top + plotH + 20).toFixed(1),
      'text-anchor': 'middle',
      fill: PALETTE.inkMuted,
      'font-family': FONT_SANS,
      'font-size': 9.5
    }, xLabel));

    /* Solver curves clipped smoothly to progress + cached refs for zero-rebuild rAF updates */
    var curveRefs = [];
    for (var ci = 0; ci < series.length; ci++) {
      var sObj = series[ci];
      var color = sObj.color || PALETTE.series[ci % PALETTE.series.length];
      var dash = sObj.dash || null;
      var pts = buildClippedPolylinePoints(sObj.values || [], maxSteps, progress, mapX, mapY, sObj.endStep);

      var pathEl = createSvgEl('path', {
        d: pts.length > 0 ? pointsToSmoothPath(pts) : '',
        fill: 'none',
        stroke: color,
        'stroke-width': ci === 0 ? 2.0 : 1.75,
        'stroke-linecap': 'round',
        'stroke-linejoin': 'round',
        'stroke-dasharray': dash
      });
      svgEl.appendChild(pathEl);

      var lastPt = pts.length > 0 ? pts[pts.length - 1] : { x: pad.left, y: pad.top };
      var dotEl = createSvgEl('circle', {
        cx: lastPt.x.toFixed(2),
        cy: lastPt.y.toFixed(2),
        r: 3.0,
        fill: color,
        stroke: PALETTE.paper,
        'stroke-width': 1.25
      });
      svgEl.appendChild(dotEl);
      curveRefs.push({ path: pathEl, dot: dotEl });
    }

    svgEl._ciraChartState = {
      key: chartKey,
      mapX: mapX,
      mapY: mapY,
      maxSteps: maxSteps,
      curves: curveRefs
    };

    if (showInlineLegend && series.length > 0) {
      var lyStart = pad.top + plotH + 35;
      for (var li = 0; li < series.length; li++) {
        var item = series[li];
        var lColor = item.color || PALETTE.series[li % PALETTE.series.length];
        var ly = lyStart + li * 15;
        var lbl = typeof item.label === 'object' ? (item.label[lang] || item.label.en) : item.label;
        var st = typeof item.stopBadge === 'object' ? (item.stopBadge[lang] || item.stopBadge.en) : (item.stopBadge || '');
        var isConv = item.stopKind === 'converged';

        svgEl.appendChild(createSvgEl('line', {
          x1: pad.left,
          y1: ly - 3,
          x2: pad.left + 14,
          y2: ly - 3,
          stroke: lColor,
          'stroke-width': 1.9,
          'stroke-linecap': 'round',
          'stroke-dasharray': item.dash || null
        }));

        svgEl.appendChild(createSvgEl('text', {
          x: pad.left + 19,
          y: ly,
          fill: PALETTE.ink,
          'font-family': FONT_SANS,
          'font-size': 9.2
        }, lbl));

        svgEl.appendChild(createSvgEl('text', {
          x: pad.left + plotW,
          y: ly,
          'text-anchor': 'end',
          fill: isConv ? PALETTE.forest : PALETTE.inkMuted,
          'font-family': FONT_MONO,
          'font-size': 8.5,
          'font-weight': isConv ? 600 : 500
        }, st));
      }
    }

    return {
      caseId: caseId,
      domainKey: resolved.domainKey,
      scale: scale,
      progress: progress,
      seriesCount: series.length
    };
  }

  /* =========================================================================
   * 5. Hero Flowing Sinogram + Curve-Hugging Wave-Packet Pulse Renderer
   * ========================================================================= */
  var HERO_FLOW_CURVES = [
    {
      baseOff: -0.143, slope: -0.22, A: 0.173, k: 5.18, ph: 0.35, speed: 0.26,
      B: 0.050, k2: 8.78, ph2: 1.10, rgb: [23, 105, 76], op: 0.24, sw: 1.25,
      mobile: true, pulse: null
    },
    {
      baseOff: -0.054, slope: -0.18, A: 0.209, k: 4.61, ph: 1.35, speed: 0.22,
      B: 0.043, k2: 7.78, ph2: 2.30, rgb: [82, 183, 136], op: 0.30, sw: 1.20,
      mobile: true, pulse: { period: 12.0, phase0: 0.18, mobile: true }
    },
    {
      baseOff: 0.036, slope: -0.20, A: 0.191, k: 5.62, ph: 2.55, speed: -0.25,
      B: 0.057, k2: 8.35, ph2: 0.40, rgb: [23, 105, 76], op: 0.19, sw: 1.05,
      mobile: false, pulse: null
    },
    {
      baseOff: 0.125, slope: -0.16, A: 0.161, k: 4.90, ph: 3.70, speed: 0.24,
      B: 0.041, k2: 9.22, ph2: 1.90, rgb: [82, 183, 136], op: 0.26, sw: 1.10,
      mobile: true, pulse: { period: 15.5, phase0: 0.66, mobile: false }
    },
    {
      baseOff: -0.221, slope: -0.15, A: 0.141, k: 5.90, ph: 4.95, speed: -0.20,
      B: 0.033, k2: 7.49, ph2: 3.00, rgb: [23, 105, 76], op: 0.13, sw: 0.90,
      mobile: false, pulse: null
    }
  ];

  function evalHeroCurveY(c, x, cssW, cssH, t) {
    var baseY = 0.507 * cssH + c.baseOff * cssH;
    var slant = (x - cssW * 0.5) * c.slope;
    var primary = c.A * cssH * Math.sin((x / cssW) * c.k + c.ph + c.speed * t);
    var harmonic = c.B * cssH * Math.cos((x / cssW) * c.k2 + c.ph2 - c.speed * 0.55 * t);
    return baseY + slant + primary + harmonic;
  }

  function renderHeroFlowCanvas(canvas, elapsedSec, opts) {
    if (!canvas) return null;
    var cssW = canvas.clientWidth;
    var cssH = canvas.clientHeight;
    if (cssW < 20 || cssH < 20) return null;

    var o = opts || {};
    var reduced = !!o.reducedMotion;
    var introAlpha = o.introAlpha === undefined ? 1 : clamp(o.introAlpha, 0, 1);
    var t = reduced ? 0 : (elapsedSec || 0);

    var dpr = Math.min(global.devicePixelRatio || 1, 2);
    var targetW = Math.round(cssW * dpr);
    var targetH = Math.round(cssH * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }

    var ctx = canvas.getContext('2d');
    if (!ctx) return null;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    if (introAlpha <= 0.001) {
      return { width: cssW, height: cssH, curveCount: 0, pulseCount: 0 };
    }

    var isNarrow = cssW < 640;
    var steps = isNarrow ? 72 : 120;
    var xMin = -16;
    var xSpan = cssW + 32;
    var curveCount = 0;
    var pulseCount = 0;

    /* 1. Draw unbroken silk-like diagonal sinogram curves */
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    for (var i = 0; i < HERO_FLOW_CURVES.length; i++) {
      var c = HERO_FLOW_CURVES[i];
      if (isNarrow && !c.mobile) continue;
      curveCount++;

      ctx.beginPath();
      for (var s = 0; s <= steps; s++) {
        var x = xMin + (s / steps) * xSpan;
        var y = evalHeroCurveY(c, x, cssW, cssH, t);
        if (s === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = 'rgba(' + c.rgb[0] + ',' + c.rgb[1] + ',' + c.rgb[2] + ',' + (c.op * introAlpha).toFixed(4) + ')';
      ctx.lineWidth = c.sw;
      ctx.stroke();
    }

    /* 2. Draw curve-hugging wave-packet pulses (tail + soft halo + crisp core) */
    var tailLen = Math.min(118, Math.max(64, cssW * 0.11));
    var tailSegs = 22;
    for (var j = 0; j < HERO_FLOW_CURVES.length; j++) {
      var pc = HERO_FLOW_CURVES[j];
      if (!pc.pulse) continue;
      if (isNarrow && !pc.pulse.mobile) continue;
      pulseCount++;

      var u = (((t / pc.pulse.period) + pc.pulse.phase0) % 1 + 1) % 1;
      var hx = -tailLen + u * (cssW + tailLen * 2);
      var hy = evalHeroCurveY(pc, hx, cssW, cssH, t);

      /* Curved fading tail hugging the exact real-time sine curve */
      ctx.lineWidth = 1.95;
      for (var k = 0; k < tailSegs; k++) {
        var f0 = k / tailSegs;
        var f1 = (k + 1) / tailSegs;
        var px0 = hx - tailLen * (1 - f0);
        var px1 = hx - tailLen * (1 - f1);
        var py0 = evalHeroCurveY(pc, px0, cssW, cssH, t);
        var py1 = evalHeroCurveY(pc, px1, cssW, cssH, t);
        var fMid = (f0 + f1) * 0.5;
        var aTail = fMid * fMid * 0.70 * introAlpha;
        var rCol = Math.round(lerp(82, 23, fMid));
        var gCol = Math.round(lerp(183, 105, fMid));
        var bCol = Math.round(lerp(136, 76, fMid));
        ctx.beginPath();
        ctx.moveTo(px0, py0);
        ctx.lineTo(px1, py1);
        ctx.strokeStyle = 'rgba(' + rCol + ',' + gCol + ',' + bCol + ',' + aTail.toFixed(4) + ')';
        ctx.stroke();
      }

      /* Soft mint outer aura */
      var auraR = 9.0;
      var auraGrad = ctx.createRadialGradient(hx, hy, 0.5, hx, hy, auraR);
      auraGrad.addColorStop(0, 'rgba(82, 183, 136, ' + (0.28 * introAlpha).toFixed(4) + ')');
      auraGrad.addColorStop(1, 'rgba(82, 183, 136, 0)');
      ctx.fillStyle = auraGrad;
      ctx.beginPath();
      ctx.arc(hx, hy, auraR, 0, Math.PI * 2);
      ctx.fill();

      /* Crisp deep-forest core dot */
      ctx.fillStyle = 'rgba(23, 105, 76, ' + (0.80 * introAlpha).toFixed(4) + ')';
      ctx.beginPath();
      ctx.arc(hx, hy, 2.8, 0, Math.PI * 2);
      ctx.fill();
    }

    /* 3. Smooth elliptical center typography calm window (destination-out keeps ~15% whisper behind CIRA) */
    ctx.save();
    ctx.globalCompositeOperation = 'destination-out';
    var cx = cssW * 0.5;
    var cy = cssH * 0.48;
    var rx = Math.min(410, cssW * 0.36);
    var ry = Math.min(225, cssH * 0.37);
    ctx.translate(cx, cy);
    ctx.scale(rx, ry);
    var centerErase = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
    centerErase.addColorStop(0, 'rgba(0, 0, 0, 0.86)');
    centerErase.addColorStop(0.50, 'rgba(0, 0, 0, 0.78)');
    centerErase.addColorStop(0.80, 'rgba(0, 0, 0, 0.10)');
    centerErase.addColorStop(1, 'rgba(0, 0, 0, 0)');
    ctx.fillStyle = centerErase;
    ctx.beginPath();
    ctx.arc(0, 0, 1, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    /* 4. Smooth horizontal left/right edge fade into pure paper */
    ctx.save();
    ctx.globalCompositeOperation = 'destination-in';
    var lrFade = ctx.createLinearGradient(0, 0, cssW, 0);
    lrFade.addColorStop(0, 'rgba(0, 0, 0, 0)');
    lrFade.addColorStop(0.08, 'rgba(0, 0, 0, 1)');
    lrFade.addColorStop(0.92, 'rgba(0, 0, 0, 1)');
    lrFade.addColorStop(1, 'rgba(0, 0, 0, 0)');
    ctx.fillStyle = lrFade;
    ctx.fillRect(0, 0, cssW, cssH);
    ctx.restore();

    return {
      width: cssW,
      height: cssH,
      curveCount: curveCount,
      pulseCount: pulseCount
    };
  }

  global.CIRA_VISUALS = {
    PALETTE: PALETTE,
    evalSequentialRGB: evalSequentialRGB,
    evalDivergingRGB: evalDivergingRGB,
    renderPhantomCanvas: renderPhantomCanvas,
    renderTrajectoryChart: renderTrajectoryChart,
    renderTrajectoryLegend: renderTrajectoryLegend,
    renderHeroFlowCanvas: renderHeroFlowCanvas
  };
})(typeof window !== 'undefined' ? window : globalThis);
