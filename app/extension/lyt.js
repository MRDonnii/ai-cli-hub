// Sender lyden fra mikrofonen videre i små stykker
registerProcessor('aihub-ear', class extends AudioWorkletProcessor {
  constructor() { super(); this.b = new Float32Array(1024); this.n = 0; }
  process(i) {
    const c = i[0][0];
    if (c) for (const x of c) { this.b[this.n++] = x; if (this.n === 1024) { this.port.postMessage(this.b.slice()); this.n = 0; } }
    return true;
  }
});
