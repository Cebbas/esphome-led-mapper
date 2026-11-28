#!/usr/bin/env python3
"""
Write a self-contained HTML page that shows a 3D mapping (from
combine_views.py) as a point cloud you can drag to rotate - the closest
thing to the 3D preview in Twinkly's app. No dependencies and no internet
needed: open the file in any browser.

Points are coloured by height, numbered on hover, and consecutive LEDs in
wiring order are joined by a thin line so a wrong cable run is obvious.
Tick "depth-estimated" to highlight LEDs that were seen from only one view
(their depth is a guess, so check those first).

Usage:
    python visualize_3d.py ../mappings/tree_3d.json
"""
import argparse
import json
from pathlib import Path

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LED mapping 3D preview</title>
<style>
  html,body{margin:0;height:100%;background:#0b0f14;color:#cfd8e3;font:14px system-ui,sans-serif}
  canvas{display:block;width:100%;height:100%;touch-action:none;cursor:grab}
  #hud{position:fixed;left:10px;top:10px;background:#0b0f14cc;padding:8px 10px;border-radius:6px}
  #tip{position:fixed;pointer-events:none;background:#000a;padding:2px 6px;border-radius:4px;display:none}
</style></head><body>
<canvas id="c"></canvas>
<div id="hud">__SUMMARY__<br>drag to rotate, wheel/pinch to zoom<br>
<label><input type="checkbox" id="est"> highlight depth-estimated</label>
<label><input type="checkbox" id="wire" checked> wiring line</label></div>
<div id="tip"></div>
<script>
const pts = __POINTS__;
const cv = document.getElementById('c'), ctx = cv.getContext('2d');
const tip = document.getElementById('tip');
let yaw = 0.6, pitch = 0.25, zoom = 1, W, H;
const found = pts.filter(p => p.found);
const ys = found.map(p => p.y), ymin = Math.min(...ys), ymax = Math.max(...ys);
const cy = (ymin + ymax) / 2;
const extent = Math.max(ymax - ymin, ...found.map(p => Math.hypot(p.x, p.z) * 2), 1);
function resize(){ W = cv.width = innerWidth * devicePixelRatio; H = cv.height = innerHeight * devicePixelRatio; draw(); }
function project(p){
  const x = p.x, y = p.y - cy, z = p.z;
  const cyw = Math.cos(yaw), syw = Math.sin(yaw);
  const x1 = x * cyw + z * syw, z1 = -x * syw + z * cyw;
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  const y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;
  const s = Math.min(W, H) / extent * 0.8 * zoom;
  return {sx: W / 2 + x1 * s, sy: H / 2 - y2 * s, depth: z2, s};
}
let screen = [];
function draw(){
  ctx.clearRect(0, 0, W, H);
  const est = document.getElementById('est').checked;
  const wire = document.getElementById('wire').checked;
  screen = pts.map(p => p.found ? Object.assign({p}, project(p)) : null);
  if (wire){
    ctx.strokeStyle = '#ffffff22'; ctx.lineWidth = devicePixelRatio; ctx.beginPath();
    for (let i = 0; i < screen.length - 1; i++){
      const a = screen[i], b = screen[i + 1];
      if (a && b){ ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); }
    }
    ctx.stroke();
  }
  const order = screen.filter(Boolean).sort((a, b) => a.depth - b.depth);
  for (const q of order){
    const t = (q.p.y - ymin) / Math.max(ymax - ymin, 1);
    let color = `hsl(${120 - t * 120 + 120}, 85%, 60%)`;
    if (est && q.p.exact === false) color = '#ff5a5a';
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(q.sx, q.sy, Math.max(2, 3.5 * devicePixelRatio * (0.8 + q.depth / extent * 0.4)), 0, 7);
    ctx.fill();
  }
}
let drag = null;
cv.addEventListener('pointerdown', e => { drag = {x: e.clientX, y: e.clientY}; cv.setPointerCapture(e.pointerId); cv.style.cursor = 'grabbing'; });
cv.addEventListener('pointerup', () => { drag = null; cv.style.cursor = 'grab'; });
cv.addEventListener('pointermove', e => {
  if (drag){
    yaw += (e.clientX - drag.x) * 0.01; pitch += (e.clientY - drag.y) * 0.01;
    pitch = Math.max(-1.5, Math.min(1.5, pitch)); drag = {x: e.clientX, y: e.clientY}; draw();
  }
  let best = null, bd = 100;
  for (const q of screen){ if (!q) continue;
    const dx = q.sx / devicePixelRatio - e.clientX, dy = q.sy / devicePixelRatio - e.clientY;
    const d = dx * dx + dy * dy; if (d < bd){ bd = d; best = q; } }
  if (best){ tip.style.display = 'block'; tip.style.left = e.clientX + 12 + 'px'; tip.style.top = e.clientY + 12 + 'px';
    tip.textContent = '#' + best.p.index; } else tip.style.display = 'none';
});
cv.addEventListener('wheel', e => { e.preventDefault(); zoom *= e.deltaY < 0 ? 1.1 : 0.9; draw(); }, {passive: false});
let pinch = null;
cv.addEventListener('touchmove', e => {
  if (e.touches.length === 2){
    const d = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    if (pinch) { zoom *= d / pinch; draw(); } pinch = d;
  }
}, {passive: true});
cv.addEventListener('touchend', () => pinch = null);
document.getElementById('est').onchange = document.getElementById('wire').onchange = draw;
addEventListener('resize', resize); resize();
</script></body></html>
"""


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("mapping_3d", help="3D mapping JSON from combine_views.py")
    p.add_argument("--output", help="HTML file to write (default: <mapping>_3d.html)")
    args = p.parse_args()

    src = Path(args.mapping_3d)
    data = json.loads(src.read_text())
    points = data["points"]
    found = [q for q in points if q["found"]]
    estimated = sum(1 for q in found if q.get("exact") is False)
    summary = f"{len(found)}/{len(points)} LEDs mapped"
    if estimated:
        summary += f", {estimated} depth-estimated"

    html = PAGE.replace("__POINTS__", json.dumps(points)).replace("__SUMMARY__", summary)
    out = Path(args.output) if args.output else src.with_name(src.stem + "_3d.html")
    out.write_text(html)
    print(f"{summary}. Wrote {out} - open it in a browser.")


if __name__ == "__main__":
    main()
