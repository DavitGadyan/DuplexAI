/**
 * AudioWorklet processors, kept as source strings so the SDK needs no bundler
 * configuration: they are loaded from a Blob URL at runtime.
 *
 * capture   mic at the device rate -> 16 kHz mono PCM16, 20 ms frames
 * playback  24 kHz PCM queue with generation gating, a short fade on flush
 *           (no click when the user barges in) and playback-position reports
 */

export const CAPTURE_PROCESSOR = "duplex-capture";
export const PLAYBACK_PROCESSOR = "duplex-playback";

const captureSource = /* js */ `
class DuplexCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const o = (options && options.processorOptions) || {};
    this.targetRate = o.targetRate || 16000;
    this.frameSamples = o.frameSamples || 320;
    this.ratio = sampleRate / this.targetRate;
    this.acc = 0;        // running sum for the box filter
    this.count = 0;      // input samples in the current output sample
    this.pos = 0;        // fractional read position
    this.frame = new Int16Array(this.frameSamples);
    this.filled = 0;
    this.sumSquares = 0;
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    for (let i = 0; i < channel.length; i++) {
      // Average the input samples that fall into one output sample: a cheap
      // low-pass that is good enough for speech and avoids aliasing artefacts.
      this.acc += channel[i];
      this.count++;
      this.pos += 1;
      if (this.pos >= this.ratio) {
        this.pos -= this.ratio;
        const s = Math.max(-1, Math.min(1, this.acc / this.count));
        this.acc = 0; this.count = 0;
        this.frame[this.filled++] = s < 0 ? s * 0x8000 : s * 0x7fff;
        this.sumSquares += s * s;
        if (this.filled === this.frameSamples) {
          const out = this.frame;
          const level = Math.sqrt(this.sumSquares / this.frameSamples);
          this.port.postMessage({ pcm: out.buffer, level }, [out.buffer]);
          this.frame = new Int16Array(this.frameSamples);
          this.filled = 0; this.sumSquares = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("${CAPTURE_PROCESSOR}", DuplexCapture);
`;

const playbackSource = /* js */ `
class DuplexPlayback extends AudioWorkletProcessor {
  constructor() {
    super();
    this.queue = [];          // { generation, samples: Float32Array, offset }
    this.minGeneration = 0;
    this.fade = 0;            // samples left in the current fade-out
    this.fadeLength = Math.round(sampleRate * 0.012);
    this.played = new Map();  // generation -> samples played
    this.current = -1;
    this.sinceReport = 0;
    this.level = 0;
    this.port.onmessage = (e) => {
      const m = e.data;
      if (m.type === "audio") {
        if (m.generation < this.minGeneration) return;   // stale: never enters the queue
        this.queue.push({ generation: m.generation, samples: new Float32Array(m.samples), offset: 0 });
      } else if (m.type === "flush") {
        this.minGeneration = Math.max(this.minGeneration, m.minGeneration);
        if (this.queue.length) this.fade = this.fadeLength;  // fade what is playing, then drop it
      } else if (m.type === "reset") {
        this.queue = []; this.fade = 0; this.played.clear(); this.current = -1;
      }
    };
  }
  report(ended) {
    if (this.current < 0) return;
    this.port.postMessage({
      type: "progress", generation: this.current,
      playedMs: Math.round((this.played.get(this.current) || 0) / sampleRate * 1000),
      ended, level: this.level,
    });
  }
  process(_inputs, outputs) {
    const out = outputs[0][0];
    let peak = 0;
    for (let i = 0; i < out.length; i++) {
      let head = this.queue[0];
      while (head && this.fade === 0 && head.generation < this.minGeneration) { this.queue.shift(); head = this.queue[0]; }
      if (!head) { out[i] = 0; continue; }
      let s = head.samples[head.offset++];
      if (this.fade > 0) {
        s *= this.fade / this.fadeLength;
        if (--this.fade === 0) {
          // Fade finished: drop everything from cancelled generations.
          this.queue = this.queue.filter((c) => c.generation >= this.minGeneration);
          head = this.queue[0];
        }
      }
      out[i] = s;
      const a = s < 0 ? -s : s; if (a > peak) peak = a;
      if (head) {
        if (head.generation !== this.current) { this.report(true); this.current = head.generation; }
        this.played.set(head.generation, (this.played.get(head.generation) || 0) + 1);
        if (head.offset >= head.samples.length) this.queue.shift();
      }
    }
    this.level = this.level * 0.8 + peak * 0.2;
    this.sinceReport += out.length;
    const drained = this.queue.length === 0;
    if (this.sinceReport >= sampleRate * 0.1 || (drained && this.current >= 0 && !this.reportedDrain)) {
      this.sinceReport = 0;
      this.report(drained);
      this.reportedDrain = drained;
    }
    if (!drained) this.reportedDrain = false;
    return true;
  }
}
registerProcessor("${PLAYBACK_PROCESSOR}", DuplexPlayback);
`;

let cachedUrl: string | null = null;

/** One Blob URL holding both processors. */
export function workletModuleUrl(): string {
  if (cachedUrl === null) {
    cachedUrl = URL.createObjectURL(new Blob([captureSource, playbackSource], { type: "application/javascript" }));
  }
  return cachedUrl;
}
