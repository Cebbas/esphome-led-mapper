// Image analysis for LED mapping, run in the browser so Home Assistant needs
// no OpenCV. Pure functions on grayscale buffers plus mapLeds(), which
// drives the whole capture through callbacks (so it can be tested without
// a camera or a strip).
//
// Method: one frame with every LED lit finds a blob per LED (positions).
// Then, for every bit of the LED index, a frame with the LEDs whose bit is
// 1 lit and a frame with the LEDs whose bit is 0 lit: a blob's bit is
// whichever of the two frames it is brighter in. Comparing the pair (not
// an absolute threshold) tolerates ambient light, and a blob that is lit in
// both or neither is rejected, which catches LEDs that merged into one
// blob. Whatever is left undecoded is retried one LED at a time.

export function boxBlur(src, w, h, r) {
  if (r <= 0) return src;
  const tmp = new Float32Array(w * h);
  const out = new Uint8ClampedArray(w * h);
  const win = 2 * r + 1;
  for (let y = 0; y < h; y++) {
    let sum = 0;
    const row = y * w;
    for (let x = -r; x <= r; x++) sum += src[row + Math.min(w - 1, Math.max(0, x))];
    for (let x = 0; x < w; x++) {
      tmp[row + x] = sum / win;
      sum += src[row + Math.min(w - 1, x + r + 1)] - src[row + Math.max(0, x - r)];
    }
  }
  for (let x = 0; x < w; x++) {
    let sum = 0;
    for (let y = -r; y <= r; y++) sum += tmp[Math.min(h - 1, Math.max(0, y)) * w + x];
    for (let y = 0; y < h; y++) {
      out[y * w + x] = sum / win;
      sum += tmp[Math.min(h - 1, y + r + 1) * w + x] - tmp[Math.max(0, y - r) * w + x];
    }
  }
  return out;
}

// Connected bright regions (8-connectivity) -> centroids.
export function findBlobs(gray, w, h, threshold, minArea = 1) {
  const seen = new Uint8Array(w * h);
  const stack = new Int32Array(w * h);
  const blobs = [];
  for (let start = 0; start < w * h; start++) {
    if (seen[start] || gray[start] < threshold) continue;
    let sp = 0, sx = 0, sy = 0, area = 0;
    stack[sp++] = start;
    seen[start] = 1;
    while (sp) {
      const p = stack[--sp];
      const px = p % w, py = (p / w) | 0;
      sx += px; sy += py; area++;
      for (let dy = -1; dy <= 1; dy++) {
        const ny = py + dy;
        if (ny < 0 || ny >= h) continue;
        for (let dx = -1; dx <= 1; dx++) {
          const nx = px + dx;
          if (nx < 0 || nx >= w) continue;
          const q = ny * w + nx;
          if (!seen[q] && gray[q] >= threshold) { seen[q] = 1; stack[sp++] = q; }
        }
      }
    }
    if (area >= minArea) blobs.push({ x: sx / area, y: sy / area, area });
  }
  return blobs;
}

export function patchMax(gray, w, h, x, y, r = 2) {
  const x0 = Math.max(0, Math.round(x) - r), x1 = Math.min(w - 1, Math.round(x) + r);
  const y0 = Math.max(0, Math.round(y) - r), y1 = Math.min(h - 1, Math.round(y) + r);
  let m = 0;
  for (let yy = y0; yy <= y1; yy++)
    for (let xx = x0; xx <= x1; xx++) m = Math.max(m, gray[yy * w + xx]);
  return m;
}

export function brightestPoint(gray, w, h) {
  // Locate with a light blur (robust to a single hot pixel), but report the
  // raw peak nearby: a heavy blur would dilute a small LED below threshold.
  const b = boxBlur(gray, w, h, 1);
  let best = -1, idx = 0;
  for (let i = 0; i < b.length; i++) if (b[i] > best) { best = b[i]; idx = i; }
  const x = idx % w, y = (idx / w) | 0;
  return { x, y, brightness: patchMax(gray, w, h, x, y, 2) };
}

export function numBits(n) {
  return Math.max(1, Math.ceil(Math.log2(Math.max(n, 2))));
}

export async function mapLeds(opts) {
  const {
    numLeds, setLeds, grabFrame, sleep, threshold = 150, settleMs = 350,
    retryMissing = true, onProgress = () => {},
  } = opts;
  const all = Array.from({ length: numLeds }, (_, i) => i);

  onProgress("Lighting all LEDs to find them...");
  await setLeds(all);
  await sleep(settleMs);
  const ref = await grabFrame();
  const { w, h } = ref;
  const blobs = findBlobs(boxBlur(ref.gray, w, h, 1), w, h, threshold);
  onProgress(`Found ${blobs.length} bright spots for ${numLeds} LEDs.`);

  const nbits = numBits(numLeds);
  const bitOn = blobs.map(() => []);
  const bitOff = blobs.map(() => []);
  let recaptured = 0;
  // A frame where far fewer blobs are lit than the pattern calls for (a
  // dropped frame, auto exposure kicking in) is captured again once instead
  // of being allowed to produce wrong bits.
  const captureFrame = async (list) => {
    const expected = blobs.length * list.length / numLeds;
    for (let attempt = 0; ; attempt++) {
      await setLeds(list);
      await sleep(settleMs * (attempt + 1));
      const f = await grabFrame();
      const lit = blobs.filter((b) => patchMax(f.gray, f.w, f.h, b.x, b.y) >= threshold).length;
      if (expected < 4 || lit >= 0.5 * expected || attempt >= 1) return f;
      recaptured++;
    }
  };
  for (let bit = 0; bit < nbits; bit++) {
    const ones = all.filter((i) => (i >> bit) & 1);
    const zeros = all.filter((i) => !((i >> bit) & 1));
    for (const [list, store] of [[ones, bitOn], [zeros, bitOff]]) {
      const f = await captureFrame(list);
      blobs.forEach((b, k) => store[k].push(patchMax(f.gray, f.w, f.h, b.x, b.y)));
    }
    onProgress(`Decoding bit ${bit + 1}/${nbits}...`);
  }

  const points = all.map((index) => ({ index, x: null, y: null, found: false }));
  const minContrast = threshold / 2;
  let rejected = 0;
  const candidates = new Map();
  blobs.forEach((b, k) => {
    let index = 0, valid = true;
    for (let bit = 0; bit < nbits; bit++) {
      const diff = bitOn[k][bit] - bitOff[k][bit];
      if (Math.abs(diff) < minContrast) { valid = false; break; }
      if (diff > 0) index |= 1 << bit;
    }
    if (!valid || index >= numLeds) { rejected++; return; }
    if (!candidates.has(index)) candidates.set(index, []);
    candidates.get(index).push(b);
  });
  // Two spots claiming the same LED means at least one is wrong and we
  // cannot tell which: leave that LED for the one-at-a-time retry.
  let ambiguous = 0;
  for (const [index, list] of candidates) {
    if (list.length > 1) { ambiguous += list.length; continue; }
    const b = list[0];
    points[index] = { index, x: Math.round(b.x), y: Math.round(b.y), found: true };
  }
  if (rejected || ambiguous)
    onProgress(`${rejected} spot(s) too dim or merged, ${ambiguous} ambiguous - will retry those LEDs.`);

  // Spot-check a spread of decoded LEDs by lighting each alone.
  const decoded = points.filter((p) => p.found).map((p) => p.index);
  const sample = [];
  const nSample = Math.min(8, decoded.length);
  for (let k = 0; k < nSample; k++) sample.push(decoded[Math.floor((k + 0.5) * decoded.length / nSample)]);
  let spotBad = 0;
  for (let n = 0; n < sample.length; n++) {
    const index = sample[n];
    onProgress(`Checking decoded LEDs (${n + 1}/${sample.length})...`);
    await setLeds([index]);
    await sleep(settleMs);
    const f = await grabFrame();
    const p = brightestPoint(f.gray, f.w, f.h);
    const q = points[index];
    if (p.brightness < threshold || Math.hypot(p.x - q.x, p.y - q.y) > 8) {
      spotBad++;
      points[index] = p.brightness >= threshold
        ? { index, x: p.x, y: p.y, found: true }
        : { index, x: null, y: null, found: false };
    }
  }
  const checks = { checked: sample.length, wrong: spotBad, recaptured, rejected, ambiguous };
  if (spotBad) onProgress(`${spotBad} of ${sample.length} spot-checks disagreed - raise the settle time if this repeats.`);

  const missing = points.filter((p) => !p.found).map((p) => p.index);
  if (retryMissing && missing.length) {
    for (let n = 0; n < missing.length; n++) {
      const index = missing[n];
      onProgress(`Retrying LED ${index} one at a time (${n + 1}/${missing.length})...`);
      await setLeds([index]);
      await sleep(settleMs);
      const f = await grabFrame();
      const p = brightestPoint(f.gray, f.w, f.h);
      if (p.brightness >= threshold)
        points[index] = { index, x: p.x, y: p.y, found: true };
    }
  }
  await setLeds([]);
  return { led_count: numLeds, frame_width: w, frame_height: h, points, reference: ref, checks };
}


// Light every LED once and count the bright spots, without mapping anything.
// Lets the user tune threshold and exposure before a full run.
export async function testDetection(opts) {
  const { numLeds, setLeds, grabFrame, sleep, threshold = 150, settleMs = 350 } = opts;
  await setLeds(Array.from({ length: numLeds }, (_, i) => i));
  await sleep(settleMs);
  const ref = await grabFrame();
  await setLeds([]);
  const blobs = findBlobs(boxBlur(ref.gray, ref.w, ref.h, 1), ref.w, ref.h, threshold);
  return { blobs, ref };
}
