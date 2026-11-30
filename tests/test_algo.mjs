// Simulated camera + strip test for custom_components/led_mapper/frontend/led-mapper-algo.js
//   node tests/test_algo.mjs
import { mapLeds, testDetection } from "../custom_components/led_mapper/frontend/led-mapper-algo.js";

const W = 320, H = 240, N = 150;
const pos = Array.from({ length: N }, (_, i) => ({
  x: 20 + (i % 15) * 19 + (i % 7), y: 20 + Math.floor(i / 15) * 21 + (i % 5),
}));
let lit = new Set();
let frames = 0, dropAt = new Set([5]); // drop (blank) frame #5 once

function render() {
  const g = new Uint8ClampedArray(W * H);
  g.fill(12);
  for (const i of lit) {
    const { x, y } = pos[i];
    for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) {
      const v = 255 - 45 * (Math.abs(dx) + Math.abs(dy));
      g[(y + dy) * W + (x + dx)] = Math.max(g[(y + dy) * W + (x + dx)], v);
    }
  }
  return g;
}
const opts = (extra = {}) => ({
  numLeds: N, threshold: 150, settleMs: 0,
  setLeds: async (on) => { lit = new Set(on); },
  grabFrame: async () => {
    frames++;
    if (dropAt.has(frames)) { dropAt.delete(frames); return { gray: new Uint8ClampedArray(W * H).fill(12), w: W, h: H }; }
    return { gray: render(), w: W, h: H };
  },
  sleep: async () => {},
  ...extra,
});

const res = await mapLeds(opts());
const found = res.points.filter((p) => p.found);
let wrong = 0;
for (const p of found) if (Math.hypot(p.x - pos[p.index].x, p.y - pos[p.index].y) > 2) wrong++;
console.log(`found ${found.length}/${N}, wrong ${wrong}, checks`, res.checks);
if (found.length !== N || wrong) { console.error("FAIL mapping"); process.exit(1); }
if (res.checks.recaptured < 1) { console.error("FAIL dropped frame was not recaptured"); process.exit(1); }
if (res.checks.wrong) { console.error("FAIL spot checks disagreed on clean data"); process.exit(1); }

// two LEDs on top of each other: both must be retried, not mis-assigned
pos[41] = { ...pos[40] };
frames = 0; dropAt = new Set();
const res2 = await mapLeds(opts());
const bad = res2.points.filter((p) => p.found && Math.hypot(p.x - pos[p.index].x, p.y - pos[p.index].y) > 2).length;
console.log(`merged case: found ${res2.points.filter((p) => p.found).length}/${N}, wrong ${bad}`);
if (bad) { console.error("FAIL merged LEDs mis-assigned"); process.exit(1); }

const t = await testDetection(opts());
console.log("test detection blobs:", t.blobs.length);
console.log("ALL OK");
