# Models

Every model the platform uses is in `registry.yaml`, runs locally, and is downloaded only by `scripts/setup_models.py`.

## Commands

```bash
make doctor                               # hardware probe and a recommended profile
make setup-models PROFILE=cpu-dev         # show the plan: models, sizes, licences
make setup-models PROFILE=cpu-dev ACCEPT=1   # download, after you have read the licences
make verify-models PROFILE=cpu-dev        # re-check sizes and SHA-256 against the registry and lock
make licenses                             # compare registry licence fields with the upstream model cards
make benchmark PROFILE=cpu-dev            # measure the running profile
```

Weights go to `models/weights/` (git-ignored). `registry.lock.json` records the checksum of every file that was downloaded. A file whose upstream publishes no digest is hashed on first download; that hash is then pinned.

## Profiles

Defined in `infra/config/platform.yaml`, with container settings in `infra/docker/profiles/<profile>.env`.

| Capability | `cpu-dev` | `gpu-16g` | `gpu-24g` |
|---|---|---|---|
| Voice dialogue | Qwen3-1.7B Q8 | Qwen3.5-4B Q5_K_M | Qwen3-4B Q5_K_M |
| Reasoning | Qwen3-4B Q4_K_M | Qwen3.5-9B Q5_K_M | Qwen3-14B Q4_K_M |
| Speech to text | faster-whisper base, int8 | large-v3-turbo, float16 | large-v3-turbo, float16 |
| Text to speech | Kokoro-82M ONNX | Kokoro-82M ONNX (CPU) | Kokoro-82M ONNX (CPU) |
| Embeddings | BGE-M3 Q4_K_M | BGE-M3 (CPU) | BGE-M3 (GPU) |
| Reranker | bge-reranker-v2-m3 Q4_K_M | same (CPU) | same (GPU) |
| VAD | Silero, WebRTC fallback | same | same |

`cpu-dev` is the only profile that has been run. The GPU profiles are configuration: correct file names, checksums and flags as far as static checks can tell, and no measurement. Whether a set fits in VRAM is known only after loading it; watch `nvidia-smi` during `make benchmark`.

`mock` uses in-process stand-ins for tests and UI work. They are labelled `is_mock` in the registry and badged in the console.

## Licences

The licence fields were read from the upstream model cards on 2026-12-08. All models in the three real profiles are listed there as Apache-2.0 or MIT. `commercial_use_reviewed` is `false` for every entry. Setting it to `true` is a human decision made after reading the weights licence, the base-model terms and, for speech models, the voice data terms. No script sets it, and the API refuses to.

Two entries are community conversions (BGE-M3 and the reranker in GGUF, the large Whisper model in CTranslate2 format). They are pinned and checksummed. Review whether a conversion is acceptable for your use.

## Honest labels

- Whisper is not a streaming model. Partial transcripts come from re-decoding the buffered audio at an interval: `streaming_mode: adapter_chunked`.
- Kokoro synthesises a sentence at a time: `streaming_mode: sentence_chunked`. Time to first audio is roughly the time to synthesise the first sentence.
- No speech model here does speaker diarization.

## Candidates without an adapter

Qwen3-ASR, Qwen3-TTS and Kyutai Moshi are in the registry as disabled entries. They have no adapter and no reviewed licence. A profile that names one is rejected.

## Adding a model

1. Add an entry to `registry.yaml` with a pinned revision, file sizes and checksums, licence fields and the capabilities the model really has.
2. If its runtime is new, implement the adapter interface in `packages/model-adapters/duplex_adapters/base.py` and register it in `factory.py`.
3. Point a profile at it in `platform.yaml` and the profile `.env` file.
4. Run `make setup-models`, `make up`, `make benchmark`, `make evaluate`.

## Evaluation data

- `evaluation/dialogue/routing.yaml`: 14 human-labelled utterances for the Voice Agent's routing. A smoke set, written for the example application. The prompt's examples were adjusted after failures on this set, so a perfect score on it is not an unbiased measure.
- `evaluation/dialogue/scenarios.yaml`: scripted conversations run through real sessions by `make evaluate`.
- `evaluation/stt`, `tts`, `reasoning`: empty. `make benchmark` measures speech recognition on audio synthesised by the local TTS model, which is a functional check, not an accuracy measurement on real speakers. A labelled recording set belongs here.
