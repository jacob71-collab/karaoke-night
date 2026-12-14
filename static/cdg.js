// CD+G (MP3+G) graphics decoder: draws the .cdg lyric graphics in sync with the audio.
// Format: 24-byte packets, 300 per second. Screen is 300x216 with a 16-colour palette.

const W = 300, H = 216, PACKET = 24, PPS = 300;
const CMD = 0x09;
const MEMORY_PRESET = 1, BORDER_PRESET = 2, TILE_NORMAL = 6, SCROLL_PRESET = 20, SCROLL_COPY = 24,
  TRANSPARENT = 28, PAL_LOW = 30, PAL_HIGH = 31, TILE_XOR = 38;

export class CDGPlayer {
  constructor(canvas) {
    this.canvas = canvas;
    canvas.width = W; canvas.height = H;
    this.ctx = canvas.getContext('2d');
    this.image = this.ctx.createImageData(W, H);
    this.data = null;
    this.reset();
  }

  load(buffer) { this.data = new Uint8Array(buffer); this.reset(); }

  reset() {
    this.pixels = new Uint8Array(W * H);
    this.palette = new Array(16).fill(0).map(() => [0, 0, 0]);
    this.hOffset = 0; this.vOffset = 0;
    this.pos = 0;           // next packet to process
    this.dirty = true;
  }

  // Bring the screen to `time` seconds.
  render(time) {
    if (!this.data) return;
    const target = Math.min(Math.floor(time * PPS), this.data.length / PACKET | 0);
    if (target < this.pos) this.reset();      // seeking backwards: replay from the start
    const d = this.data;
    while (this.pos < target) {
      const o = this.pos * PACKET;
      this.pos++;
      if ((d[o] & 0x3f) !== CMD) continue;
      const inst = d[o + 1] & 0x3f;
      const data = d.subarray(o + 4, o + 20);
      switch (inst) {
        case MEMORY_PRESET: this.memoryPreset(data); break;
        case BORDER_PRESET: this.borderPreset(data); break;
        case TILE_NORMAL: this.tile(data, false); break;
        case TILE_XOR: this.tile(data, true); break;
        case SCROLL_PRESET: this.scroll(data, false); break;
        case SCROLL_COPY: this.scroll(data, true); break;
        case PAL_LOW: this.loadPalette(data, 0); break;
        case PAL_HIGH: this.loadPalette(data, 8); break;
        case TRANSPARENT: break;
      }
    }
    if (this.dirty) this.draw();
  }

  memoryPreset(data) {
    this.pixels.fill(data[0] & 0x0f);
    this.dirty = true;
  }

  borderPreset(data) {
    const c = data[0] & 0x0f, p = this.pixels;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      if (x < 6 || x >= W - 6 || y < 12 || y >= H - 12) p[y * W + x] = c;
    }
    this.dirty = true;
  }

  tile(data, xor) {
    const c0 = data[0] & 0x0f, c1 = data[1] & 0x0f;
    const row = data[2] & 0x1f, col = data[3] & 0x3f;
    const x0 = col * 6, y0 = row * 12;
    if (x0 + 6 > W || y0 + 12 > H) return;
    const p = this.pixels;
    for (let y = 0; y < 12; y++) {
      const bits = data[4 + y] & 0x3f;
      for (let x = 0; x < 6; x++) {
        const on = (bits >> (5 - x)) & 1;
        const idx = (y0 + y) * W + x0 + x;
        const c = on ? c1 : c0;
        p[idx] = xor ? (p[idx] ^ c) : c;
      }
    }
    this.dirty = true;
  }

  scroll(data, copy) {
    const color = data[0] & 0x0f;
    const h = data[1] & 0x3f, v = data[2] & 0x3f;
    const hCmd = (h & 0x30) >> 4, vCmd = (v & 0x30) >> 4;
    this.hOffset = Math.min(h & 0x07, 5);
    this.vOffset = Math.min(v & 0x0f, 11);
    const dx = hCmd === 1 ? 6 : hCmd === 2 ? -6 : 0;
    const dy = vCmd === 1 ? 12 : vCmd === 2 ? -12 : 0;
    if (dx || dy) {
      const src = this.pixels, out = new Uint8Array(W * H);
      for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
        let sx = x - dx, sy = y - dy;
        if (copy) { sx = (sx + W) % W; sy = (sy + H) % H; out[y * W + x] = src[sy * W + sx]; }
        else out[y * W + x] = (sx < 0 || sx >= W || sy < 0 || sy >= H) ? color : src[sy * W + sx];
      }
      this.pixels = out;
    }
    this.dirty = true;
  }

  loadPalette(data, start) {
    for (let i = 0; i < 8; i++) {
      const a = data[i * 2] & 0x3f, b = data[i * 2 + 1] & 0x3f;
      const r = (a & 0x3c) >> 2, g = ((a & 0x03) << 2) | ((b & 0x30) >> 4), bl = b & 0x0f;
      this.palette[start + i] = [r * 17, g * 17, bl * 17];
    }
    this.dirty = true;
  }

  draw() {
    const img = this.image.data, p = this.pixels, pal = this.palette;
    const ho = this.hOffset, vo = this.vOffset;
    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        const sx = Math.min(W - 1, x + ho), sy = Math.min(H - 1, y + vo);
        const c = pal[p[sy * W + sx]];
        const o = (y * W + x) * 4;
        img[o] = c[0]; img[o + 1] = c[1]; img[o + 2] = c[2]; img[o + 3] = 255;
      }
    }
    this.ctx.putImageData(this.image, 0, 0);
    this.dirty = false;
  }
}
