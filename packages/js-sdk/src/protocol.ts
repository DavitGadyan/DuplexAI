/**
 * Binary audio framing (see packages/event-contracts/duplex_contracts/ws.py).
 *
 *   client -> server   0x01 | u32 sequence | PCM16 mono 16 kHz
 *   server -> client   0x02 | u32 generation_id | u32 sequence | PCM16 mono 24 kHz
 */

export const AUDIO_IN = 0x01;
export const AUDIO_OUT = 0x02;
export const INPUT_SAMPLE_RATE = 16000;
export const OUTPUT_SAMPLE_RATE = 24000;
export const INPUT_FRAME_SAMPLES = 320; // 20 ms

export function encodeAudioIn(sequence: number, pcm: Int16Array): ArrayBuffer {
  const out = new ArrayBuffer(5 + pcm.byteLength);
  const view = new DataView(out);
  view.setUint8(0, AUDIO_IN);
  view.setUint32(1, sequence >>> 0, false);
  new Uint8Array(out, 5).set(new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength));
  return out;
}

export interface AudioOutFrame {
  generationId: number;
  sequence: number;
  /** PCM16 little-endian samples at 24 kHz. */
  pcm: Int16Array;
}

export function decodeAudioOut(frame: ArrayBuffer): AudioOutFrame | null {
  if (frame.byteLength < 9) return null;
  const view = new DataView(frame);
  if (view.getUint8(0) !== AUDIO_OUT) return null;
  const body = frame.slice(9);
  return {
    generationId: view.getUint32(1, false),
    sequence: view.getUint32(5, false),
    pcm: new Int16Array(body, 0, Math.floor(body.byteLength / 2)),
  };
}

/** WebSocket close codes used by the gateway. */
export const CLOSE = {
  UNAUTHORIZED: 4401,
  SESSION_ENDED: 4408,
  PROTOCOL_ERROR: 4400,
  REPLACED: 4409,
  CAPACITY: 4429,
} as const;
