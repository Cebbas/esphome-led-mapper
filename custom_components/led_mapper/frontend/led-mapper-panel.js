import { mapLeds, testDetection } from "./led-mapper-algo.js?v=0.2.0";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const STYLE = `
  :host { display:block; background:var(--primary-background-color); color:var(--primary-text-color);
          min-height:100vh; font-family:var(--paper-font-body1_-_font-family, system-ui, sans-serif); }
  header { display:flex; align-items:center; gap:12px; padding:0 16px; height:56px;
           background:var(--app-header-background-color, var(--primary-color)); color:var(--app-header-text-color, #fff); }
  header h1 { font-size:20px; font-weight:400; margin:0; }
  main { max-width:900px; margin:0 auto; padding:16px; display:grid; gap:16px; }
  section { background:var(--card-background-color); border-radius:12px; padding:16px;
            box-shadow:var(--ha-card-box-shadow, 0 1px 3px #0003); }
  h2 { margin:0 0 12px; font-size:16px; font-weight:500; }
  .row { display:flex; flex-wrap:wrap; gap:8px 12px; align-items:center; margin:8px 0; }
  label { display:flex; flex-direction:column; font-size:12px; gap:2px; color:var(--secondary-text-color); }
  input, select, textarea { font:inherit; padding:8px; border-radius:6px; color:var(--primary-text-color);
          background:var(--secondary-background-color); border:1px solid var(--divider-color); }
  input[type=number] { width:90px; }
  input[type=checkbox] { width:auto; }
  button { font:inherit; padding:9px 14px; border-radius:8px; border:0; cursor:pointer;
           background:var(--primary-color); color:var(--text-primary-color, #fff); }
  button.secondary { background:var(--secondary-background-color); color:var(--primary-text-color); border:1px solid var(--divider-color); }
  button:disabled { opacity:.45; cursor:default; }
  video, canvas.view { width:100%; max-height:60vh; background:#000; border-radius:8px; object-fit:contain; }
  .status { font-size:13px; color:var(--secondary-text-color); min-height:1.4em; white-space:pre-wrap; }
  .error { color:var(--error-color, #db4437); }
  .views { display:flex; flex-wrap:wrap; gap:8px; }
  .chip { display:flex; gap:6px; align-items:center; padding:4px 6px 4px 10px; border-radius:16px;
          background:var(--secondary-background-color); font-size:13px; }
  .chip button { padding:2px 8px; background:transparent; color:var(--secondary-text-color); }
  textarea { width:100%; box-sizing:border-box; height:180px; font-family:monospace; font-size:12px; }
  .hint { font-size:12px; color:var(--secondary-text-color); }
  #menu { display:none; background:transparent; color:inherit; font-size:22px; padding:4px 8px; }
  :host([narrow]) #menu { display:block; }
`;

const HTML = `
<header><button id="menu">&#9776;</button><h1>LED Mapper</h1></header>
<main>
  <section>
    <h2>1. Strip</h2>
    <div class="row">
      <label>Device<select id="device"></select></label>
      <label>Camera angle (deg)<input id="angle" type="number" value="0" step="1"></label>
      <label>Brightness threshold<input id="threshold" type="number" value="150" min="20" max="250"></label>
      <label>Settle time (ms)<input id="settle" type="number" value="400" min="100" step="50"></label>
    </div>
    <div class="hint">One view is enough for a wall or flat layout. For a tree, map from 4 sides (0, 90, 180, 270) with the camera at the same height and distance, walking the same way round. 8 views, 45 degrees apart, cover LEDs hidden deep in the branches better. Avoid reflections from windows and walls, and cover stray lights in the picture.</div>
    <div id="views" class="views"></div>
  </section>
  <section>
    <h2>2. Camera</h2>
    <div class="row"><button id="cam">Start camera</button>
      <button id="test" class="secondary" disabled>Test detection</button>
      <button id="map" disabled>Map this view</button></div>
    <video id="video" playsinline muted autoplay></video>
    <div id="status" class="status"></div>
  </section>
  <section id="resultBox" hidden>
    <h2>3. Check the view</h2>
    <canvas id="result" class="view"></canvas>
    <div class="row"><button id="save">Save as view</button>
      <button id="discard" class="secondary">Discard</button></div>
  </section>
  <section>
    <h2>4. Preview and output</h2>
    <div class="row"><label class="row"><input id="autocenter" type="checkbox">auto-center views</label>
      <button id="preview" class="secondary">Show 3D preview</button></div>
    <canvas id="three" class="view" style="touch-action:none;height:360px" hidden></canvas>
    <div id="previewInfo" class="status"></div>
    <div class="row">
      <label>Grid width<input id="gw" type="number" value="16" min="1" max="512"></label>
      <label>Grid height<input id="gh" type="number" value="16" min="1" max="512"></label>
      <label>Output<select id="kind">
        <option value="wled_ledmap">WLED ledmap1.json (2D grid)</option>
        <option value="wled_height_ledmap">WLED ledmap1.json (height order, 1D)</option>
        <option value="esphome_pixel_mapper">ESPHome pixel_mapper</option>
        <option value="raw_2d">Raw 2D mapping (JSON)</option>
        <option value="mapping_3d">3D mapping (JSON)</option></select></label>
      <button id="suggest" class="secondary">Suggest grid size</button>
      <button id="gen">Generate</button>
      <button id="install" class="secondary">Install ledmap on WLED</button>
    </div>
    <div id="outNote" class="status"></div>
    <textarea id="out" readonly hidden></textarea>
    <div class="row"><button id="copy" class="secondary" hidden>Copy</button>
      <button id="download" class="secondary" hidden>Download</button></div>
  </section>
</main>`;

class LedMapperPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._busy = false;
    this._last = null;
    this._yaw = 0.6; this._pitch = 0.25; this._zoom = 1; this._pts = null;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._init();
  }
  set narrow(v) { v ? this.setAttribute("narrow", "") : this.removeAttribute("narrow"); }
  set panel(_v) {}
  set route(_v) {}

  $(id) { return this.shadowRoot.getElementById(id); }
  ws(msg) { return this._hass.callWS(msg); }
  get entryId() { return this.$("device").value; }

  _status(text, isError = false) {
    const el = this.$("status");
    el.textContent = text;
    el.classList.toggle("error", isError);
  }

  async _init() {
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>${HTML}`;
    this.$("menu").onclick = () =>
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    this.$("cam").onclick = () => this._toggleCamera();
    this.$("map").onclick = () => this._run(() => this._map());
    this.$("test").onclick = () => this._run(() => this._test());
    this.$("suggest").onclick = () => this._run(() => this._suggest());
    this.$("save").onclick = () => this._run(() => this._saveView());
    this.$("discard").onclick = () => { this._last = null; this.$("resultBox").hidden = true; };
    this.$("device").onchange = () => this._loadViews();
    this.$("preview").onclick = () => this._run(() => this._preview());
    this.$("gen").onclick = () => this._run(() => this._generate());
    this.$("install").onclick = () => this._run(() => this._install());
    this.$("copy").onclick = () => navigator.clipboard.writeText(this.$("out").value);
    this.$("download").onclick = () => this._download();
    this._bindThree();
    try {
      const devices = await this.ws({ type: "led_mapper/devices" });
      const sel = this.$("device");
      for (const d of devices) {
        const o = document.createElement("option");
        o.value = d.entry_id;
        o.textContent = `${d.title} (${d.num_leds} LEDs)`;
        sel.appendChild(o);
      }
      if (!devices.length) this._status("No strips configured. Add the LED Mapper integration first.", true);
      await this._loadViews();
    } catch (e) { this._status(`Could not load devices: ${e.message || e}`, true); }
  }

  async _run(fn) {
    if (this._busy) return;
    this._busy = true;
    this.shadowRoot.querySelectorAll("button").forEach((b) => (b.dataset.was = b.disabled, b.disabled = true));
    try { await fn(); }
    catch (e) { this._status(e.message || String(e), true); }
    finally {
      this._busy = false;
      this.shadowRoot.querySelectorAll("button").forEach((b) => { b.disabled = b.dataset.was === "true"; });
      this.$("map").disabled = !this._stream;
    }
  }

  async _loadViews() {
    if (!this.entryId) return;
    const views = await this.ws({ type: "led_mapper/views", entry_id: this.entryId });
    this._renderViews(views);
  }

  _renderViews(views) {
    const box = this.$("views");
    box.textContent = "";
    if (!views.length) { box.textContent = "No saved views yet."; return; }
    for (const v of views) {
      const chip = document.createElement("div");
      chip.className = "chip";
      chip.append(`${v.angle}°: ${v.found}/${v.total} LEDs`);
      const del = document.createElement("button");
      del.textContent = "✕";
      del.title = "Delete view";
      del.onclick = () => this._run(async () => {
        this._renderViews(await this.ws({ type: "led_mapper/delete_view", entry_id: this.entryId, angle: v.angle }));
      });
      chip.append(del);
      box.append(chip);
    }
  }

  // ---- camera ----
  async _toggleCamera() {
    if (this._stream) {
      this._stream.getTracks().forEach((t) => t.stop());
      this._stream = null;
      this.$("video").srcObject = null;
      this.$("cam").textContent = "Start camera";
      this.$("map").disabled = true;
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      this._status("The browser blocks the camera on this page. Open Home Assistant over HTTPS (for example Nabu Casa or a reverse proxy), or allow camera access in the companion app.", true);
      return;
    }
    try {
      this._stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
    } catch (e) { this._status(`Camera not available: ${e.message || e}`, true); return; }
    // Best effort: stop auto exposure from blowing out when all LEDs light up.
    try { await this._stream.getVideoTracks()[0].applyConstraints({ advanced: [{ exposureMode: "manual" }] }); } catch (_) {}
    const v = this.$("video");
    v.srcObject = this._stream;
    await v.play().catch(() => {});
    this.$("cam").textContent = "Stop camera";
    this.$("map").disabled = false;
    this.$("test").disabled = false;
    this._status("Camera running. Keep the phone still, in a dark room, with the strip in view.");
  }

  async _nextFrame() {
    const v = this.$("video");
    if (v.requestVideoFrameCallback) await new Promise((r) => v.requestVideoFrameCallback(() => r()));
    else await sleep(80);
  }

  async _grabFrame() {
    await this._nextFrame();
    await this._nextFrame();
    const v = this.$("video");
    const w = v.videoWidth, h = v.videoHeight;
    if (!w) throw new Error("Camera has no picture yet.");
    const c = this._work || (this._work = document.createElement("canvas"));
    c.width = w; c.height = h;
    const ctx = c.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(v, 0, 0, w, h);
    const rgba = ctx.getImageData(0, 0, w, h).data;
    const gray = new Uint8ClampedArray(w * h);
    for (let i = 0, j = 0; i < gray.length; i++, j += 4)
      gray[i] = (rgba[j] * 77 + rgba[j + 1] * 150 + rgba[j + 2] * 29) >> 8;
    return { gray, w, h };
  }

  // ---- mapping ----
  async _map() {
    const entry_id = this.entryId;
    if (!entry_id) throw new Error("Pick a device first.");
    if (!this._stream) throw new Error("Start the camera first.");
    const { num_leds } = await this.ws({ type: "led_mapper/prepare", entry_id });
    let result;
    try {
      result = await mapLeds({
        numLeds: num_leds,
        threshold: Number(this.$("threshold").value) || 150,
        settleMs: Number(this.$("settle").value) || 400,
        setLeds: (on) => this.ws({ type: "led_mapper/set_leds", entry_id, on }),
        grabFrame: () => this._grabFrame(),
        sleep,
        onProgress: (m) => this._status(m),
      });
    } finally {
      await this.ws({ type: "led_mapper/finish", entry_id }).catch(() => {});
    }
    this._last = result;
    const found = result.points.filter((p) => p.found).length;
    const c = result.checks;
    const extra = c ? ` Spot-check: ${c.checked - c.wrong}/${c.checked} agreed.` : "";
    this._status(`Done: ${found}/${num_leds} LEDs found.${extra} Check the picture below, then save the view.`);
    this._drawResult(result);
  }

  async _test() {
    const entry_id = this.entryId;
    if (!entry_id) throw new Error("Pick a device first.");
    if (!this._stream) throw new Error("Start the camera first.");
    const { num_leds } = await this.ws({ type: "led_mapper/prepare", entry_id });
    let res;
    try {
      res = await testDetection({
        numLeds: num_leds,
        threshold: Number(this.$("threshold").value) || 150,
        settleMs: Number(this.$("settle").value) || 400,
        setLeds: (on) => this.ws({ type: "led_mapper/set_leds", entry_id, on }),
        grabFrame: () => this._grabFrame(),
        sleep,
      });
    } finally {
      await this.ws({ type: "led_mapper/finish", entry_id }).catch(() => {});
    }
    this._drawResult({ reference: res.ref, points: res.blobs.map((b, i) => ({ index: i, x: b.x, y: b.y, found: true })) });
    const n = res.blobs.length;
    let advice = "Looks reasonable.";
    if (n < num_leds * 0.6) advice = "Far fewer spots than LEDs: lower the threshold, move closer or raise the strip's brightness.";
    else if (n > num_leds * 1.2) advice = "More spots than LEDs: raise the threshold or cover reflections and stray lights.";
    this._status(`Test: ${n} bright spots for ${num_leds} LEDs (dots are numbered by spot, not LED). ${advice}`);
  }

  async _suggest() {
    const res = await this.ws({ type: "led_mapper/suggest_grid", entry_id: this.entryId,
                                auto_center: this.$("autocenter").checked });
    this.$("gw").value = res.width;
    this.$("gh").value = res.height;
    this.$("outNote").textContent = `Suggested ${res.width} x ${res.height} grid (${Math.round(res.fill * 100)}% of cells used, ${res.collisions} LEDs sharing a cell).`;
  }

  _drawResult(result) {
    const { reference: ref, points } = result;
    const cv = this.$("result");
    cv.width = ref.w; cv.height = ref.h;
    const ctx = cv.getContext("2d");
    const img = ctx.createImageData(ref.w, ref.h);
    for (let i = 0, j = 0; i < ref.gray.length; i++, j += 4) {
      img.data[j] = img.data[j + 1] = img.data[j + 2] = ref.gray[i] * 0.45; img.data[j + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
    const size = Math.max(10, ref.w / 90);
    ctx.font = `${size}px sans-serif`;
    for (const p of points) {
      if (!p.found) continue;
      ctx.fillStyle = "#3ddc84";
      ctx.beginPath(); ctx.arc(p.x, p.y, size / 3, 0, 7); ctx.fill();
      ctx.fillText(String(p.index), p.x + size / 2, p.y - size / 2);
    }
    const missing = points.filter((p) => !p.found).map((p) => p.index);
    if (missing.length) {
      ctx.fillStyle = "#ff6b6b";
      ctx.fillText(`missing: ${missing.slice(0, 25).join(", ")}${missing.length > 25 ? " ..." : ""}`, 10, ref.h - 12);
    }
    this.$("resultBox").hidden = false;
  }

  async _saveView() {
    if (!this._last) return;
    const { reference, checks, ...mapping } = this._last;
    const angle = Number(this.$("angle").value) || 0;
    await this.ws({ type: "led_mapper/save_view", entry_id: this.entryId, angle, mapping });
    this._last = null;
    this.$("resultBox").hidden = true;
    await this._loadViews();
    this._status(`Saved view at ${angle}°. Move the camera to the next angle, update the angle field and map again.`);
  }

  // ---- 3D preview ----
  async _preview() {
    const res = await this.ws({ type: "led_mapper/preview", entry_id: this.entryId,
                                auto_center: this.$("autocenter").checked });
    this._pts = res.points.filter((p) => p.found);
    this.$("previewInfo").textContent = res.summary +
      " (blue-to-green = measured, red = depth estimated from one side, white = interpolated)";
    this.$("three").hidden = false;
    this._drawThree();
  }

  _bindThree() {
    const cv = this.$("three");
    let drag = null;
    cv.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY }; cv.setPointerCapture(e.pointerId); });
    cv.addEventListener("pointerup", () => { drag = null; });
    cv.addEventListener("pointermove", (e) => {
      if (!drag) return;
      this._yaw += (e.clientX - drag.x) * 0.01;
      this._pitch = Math.max(-1.5, Math.min(1.5, this._pitch + (e.clientY - drag.y) * 0.01));
      drag = { x: e.clientX, y: e.clientY };
      this._drawThree();
    });
    cv.addEventListener("wheel", (e) => { e.preventDefault(); this._zoom *= e.deltaY < 0 ? 1.1 : 0.9; this._drawThree(); }, { passive: false });
  }

  _drawThree() {
    const pts = this._pts;
    const cv = this.$("three");
    if (!pts || !pts.length) return;
    const W = (cv.width = cv.clientWidth * devicePixelRatio);
    const H = (cv.height = cv.clientHeight * devicePixelRatio);
    const ctx = cv.getContext("2d");
    const ys = pts.map((p) => p.y), ymin = Math.min(...ys), ymax = Math.max(...ys), cy = (ymin + ymax) / 2;
    const extent = Math.max(ymax - ymin, ...pts.map((p) => Math.hypot(p.x, p.z) * 2), 1);
    const s = (Math.min(W, H) / extent) * 0.8 * this._zoom;
    const cyw = Math.cos(this._yaw), syw = Math.sin(this._yaw), cp = Math.cos(this._pitch), sp = Math.sin(this._pitch);
    const proj = pts.map((p) => {
      const x1 = p.x * cyw + p.z * syw, z1 = -p.x * syw + p.z * cyw, y = p.y - cy;
      return { p, sx: W / 2 + x1 * s, sy: H / 2 - (y * cp - z1 * sp) * s, d: y * sp + z1 * cp };
    }).sort((a, b) => a.d - b.d);
    ctx.fillStyle = "#0b0f14"; ctx.fillRect(0, 0, W, H);
    for (const q of proj) {
      const t = (q.p.y - ymin) / Math.max(ymax - ymin, 1);
      ctx.fillStyle = q.p.kind === "interpolated" ? "#ffffff"
        : q.p.exact === false ? "#ff5a5a" : `hsl(${240 - t * 120}, 85%, 60%)`;
      ctx.beginPath(); ctx.arc(q.sx, q.sy, 3.5 * devicePixelRatio, 0, 7); ctx.fill();
    }
  }

  // ---- output ----
  _outArgs() {
    return { entry_id: this.entryId, width: Number(this.$("gw").value) || 16,
             height: Number(this.$("gh").value) || 16, auto_center: this.$("autocenter").checked };
  }

  async _generate() {
    const res = await this.ws({ type: "led_mapper/output", kind: this.$("kind").value, ...this._outArgs() });
    this._outFile = res;
    this.$("out").value = res.text;
    for (const id of ["out", "copy", "download"]) this.$(id).hidden = false;
    this.$("outNote").textContent = res.note;
  }

  _download() {
    if (!this._outFile) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([this._outFile.text], { type: "text/plain" }));
    a.download = this._outFile.filename;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  async _install() {
    const kind = this.$("kind").value === "wled_height_ledmap" ? "wled_height_ledmap" : "wled_ledmap";
    const res = await this.ws({ type: "led_mapper/install_ledmap", kind, ...this._outArgs() });
    const tail = kind === "wled_ledmap"
      ? " The map carries its own width and height; if WLED still shows the old size, check Config > 2D Configuration."
      : " Keep WLED in 1D mode for this map.";
    this.$("outNote").textContent = `${res.message} ${res.note}${tail}`;
  }
}

customElements.define("led-mapper-panel", LedMapperPanel);
