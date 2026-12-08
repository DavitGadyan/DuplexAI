import { INPUT_FRAME_SAMPLES, INPUT_SAMPLE_RATE, OUTPUT_SAMPLE_RATE } from "../protocol";
import { CAPTURE_PROCESSOR, PLAYBACK_PROCESSOR, workletModuleUrl } from "./worklets";

export interface MicrophoneOptions {
  deviceId?: string;
  /** Browser echo cancellation. Leave on: it is what keeps the agent from interrupting itself. */
  echoCancellation?: boolean;
  noiseSuppression?: boolean;
  autoGainControl?: boolean;
}

/** Captures the microphone and delivers 16 kHz PCM16 frames of 20 ms. */
export class MicrophoneCapture {
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  level = 0;

  async start(onFrame: (pcm: Int16Array) => void, options: MicrophoneOptions = {}): Promise<void> {
    if (this.context) return;
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      throw new Error("Microphone capture is not available in this browser or context (HTTPS or localhost is required).");
    }
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        deviceId: options.deviceId ? { exact: options.deviceId } : undefined,
        channelCount: 1,
        echoCancellation: options.echoCancellation ?? true,
        noiseSuppression: options.noiseSuppression ?? true,
        autoGainControl: options.autoGainControl ?? true,
      },
    });
    const context = new AudioContext();
    this.context = context;
    await context.audioWorklet.addModule(workletModuleUrl());
    const source = context.createMediaStreamSource(this.stream);
    const node = new AudioWorkletNode(context, CAPTURE_PROCESSOR, {
      numberOfInputs: 1,
      numberOfOutputs: 0,
      processorOptions: { targetRate: INPUT_SAMPLE_RATE, frameSamples: INPUT_FRAME_SAMPLES },
    });
    node.port.onmessage = (event: MessageEvent<{ pcm: ArrayBuffer; level: number }>) => {
      this.level = event.data.level;
      onFrame(new Int16Array(event.data.pcm));
    };
    source.connect(node);
    this.node = node;
    if (context.state === "suspended") await context.resume();
  }

  get active(): boolean {
    return this.context !== null;
  }

  async stop(): Promise<void> {
    this.node?.port.close();
    this.node?.disconnect();
    this.stream?.getTracks().forEach((track) => track.stop());
    const context = this.context;
    this.node = null;
    this.stream = null;
    this.context = null;
    this.level = 0;
    if (context && context.state !== "closed") await context.close();
  }
}

export interface PlaybackProgress {
  generationId: number;
  playedMs: number;
  ended: boolean;
}

/**
 * Plays agent audio. Frames carry a generation ID; `flush(minGeneration)` fades out
 * whatever is playing and makes every frame of an older generation unplayable, both
 * already queued and still in flight (spec §8.3: stale chunks never play).
 */
export class AudioPlayback {
  private context: AudioContext | null = null;
  private node: AudioWorkletNode | null = null;
  private starting: Promise<void> | null = null;
  private minGeneration = 0;
  level = 0;
  onProgress: ((progress: PlaybackProgress) => void) | null = null;

  /** Must be called from a user gesture at least once (autoplay policy). */
  async start(): Promise<void> {
    if (this.node) return;
    this.starting ??= (async () => {
      const context = new AudioContext({ sampleRate: OUTPUT_SAMPLE_RATE, latencyHint: "interactive" });
      await context.audioWorklet.addModule(workletModuleUrl());
      const node = new AudioWorkletNode(context, PLAYBACK_PROCESSOR, { numberOfInputs: 0, numberOfOutputs: 1, outputChannelCount: [1] });
      node.port.onmessage = (event: MessageEvent<{ type: string; generation: number; playedMs: number; ended: boolean; level: number }>) => {
        this.level = event.data.level;
        this.onProgress?.({ generationId: event.data.generation, playedMs: event.data.playedMs, ended: event.data.ended });
      };
      node.connect(context.destination);
      this.context = context;
      this.node = node;
      if (context.state === "suspended") await context.resume();
    })();
    await this.starting;
  }

  /** Returns false when the frame was rejected as stale. */
  enqueue(generationId: number, pcm: Int16Array): boolean {
    if (generationId < this.minGeneration) return false;
    if (!this.node) return true; // audio not started yet: nothing to play, not stale
    const samples = new Float32Array(pcm.length);
    for (let i = 0; i < pcm.length; i++) samples[i] = pcm[i] / 0x8000;
    this.node.port.postMessage({ type: "audio", generation: generationId, samples: samples.buffer }, [samples.buffer]);
    return true;
  }

  flush(minGeneration: number): void {
    this.minGeneration = Math.max(this.minGeneration, minGeneration);
    this.node?.port.postMessage({ type: "flush", minGeneration: this.minGeneration });
  }

  async stop(): Promise<void> {
    const context = this.context;
    this.node?.port.close();
    this.node?.disconnect();
    this.node = null;
    this.context = null;
    this.starting = null;
    this.level = 0;
    if (context && context.state !== "closed") await context.close();
  }
}
