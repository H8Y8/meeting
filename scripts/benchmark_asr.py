"""D 系列：ASR 替代路線 Benchmark

用同一段音檔（前 3 分鐘）比較三種 ASR 路線：
1. Qwen3-ASR (PyTorch MPS) — 現行方案
2. mlx-qwen3-asr (MLX Metal) — Apple Silicon 原生
3. faster-whisper large-v3 (CTranslate2 CPU) — 備案

比較指標：推論速度、輸出品質（人工判讀）
"""

import time
import json
import soundfile as sf
import numpy as np
from pathlib import Path

WAV_PATH = "data/input/meeting.wav"
OUT_DIR = Path("data/intermediate/benchmark")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 取前 3 分鐘做 benchmark
CLIP_SEC = 180


def load_clip():
    audio, sr = sf.read(WAV_PATH)
    assert sr == 16000
    clip = audio[: int(CLIP_SEC * sr)]
    clip_path = OUT_DIR / "clip_3min.wav"
    sf.write(str(clip_path), clip, sr)
    print(f"Benchmark clip: {CLIP_SEC}s, {len(clip)} samples")
    return clip, sr, str(clip_path)


# ── 1. Qwen3-ASR (PyTorch MPS) ──────────────────────────
def bench_qwen3(clip, sr):
    import torch
    from qwen_asr import Qwen3ASRModel

    print("\n[1/3] Qwen3-ASR (PyTorch MPS)")
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    print(f"  Device: {device}")

    t0 = time.time()
    model = Qwen3ASRModel.from_pretrained(
        "Qwen/Qwen3-ASR-1.7B",
        forced_aligner="Qwen/Qwen3-ForcedAligner-0.6B",
        forced_aligner_kwargs=dict(dtype=torch.bfloat16, device_map=device),
        max_inference_batch_size=4,
        max_new_tokens=512,
        dtype=torch.bfloat16,
        device_map=device,
    )
    load_time = time.time() - t0

    t1 = time.time()
    results = model.transcribe(
        audio=(clip, sr),
        language="Chinese",
        context="",
        return_time_stamps=True,
    )
    infer_time = time.time() - t1

    r = results[0]
    segments = []
    if r.time_stamps:
        for item in r.time_stamps.items:
            segments.append({"start": item.start_time, "end": item.end_time, "text": item.text})

    del model
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()

    return {
        "engine": "qwen3-asr (PyTorch MPS)",
        "load_sec": round(load_time, 1),
        "infer_sec": round(infer_time, 1),
        "rtf": round(infer_time / CLIP_SEC, 3),
        "text": r.text,
        "num_segments": len(segments),
        "segments": segments,
    }


# ── 2. mlx-qwen3-asr (MLX Metal) ────────────────────────
def bench_mlx(clip_path):
    import mlx_qwen3_asr

    print("\n[2/3] mlx-qwen3-asr (MLX Metal)")

    # load_model returns (model, config) tuple
    t0 = time.time()
    model_obj, _ = mlx_qwen3_asr.load_model("Qwen/Qwen3-ASR-1.7B")
    aligner = mlx_qwen3_asr.ForcedAligner("Qwen/Qwen3-ForcedAligner-0.6B")
    load_time = time.time() - t0

    t1 = time.time()
    result = mlx_qwen3_asr.transcribe(
        audio=clip_path,
        model=model_obj,
        forced_aligner=aligner,
        language="Chinese",
        context="",
        return_timestamps=True,
    )
    infer_time = time.time() - t1

    segments = result.segments or []

    del model_obj, aligner

    return {
        "engine": "mlx-qwen3-asr (MLX Metal)",
        "load_sec": round(load_time, 1),
        "infer_sec": round(infer_time, 1),
        "rtf": round(infer_time / CLIP_SEC, 3),
        "text": result.text,
        "num_segments": len(segments),
        "segments": segments,
    }


# ── 3. faster-whisper large-v3 (CTranslate2) ────────────
def bench_faster_whisper(clip_path):
    from faster_whisper import WhisperModel

    print("\n[3/3] faster-whisper large-v3 (CTranslate2 CPU)")

    t0 = time.time()
    model = WhisperModel("large-v3", device="cpu", compute_type="int8")
    load_time = time.time() - t0

    t1 = time.time()
    segs_iter, info = model.transcribe(
        clip_path,
        language="zh",
        beam_size=5,
    )
    segments = []
    full_text = ""
    for seg in segs_iter:
        segments.append({"start": round(seg.start, 3), "end": round(seg.end, 3), "text": seg.text.strip()})
        full_text += seg.text
    infer_time = time.time() - t1

    del model

    return {
        "engine": "faster-whisper large-v3 (CPU int8)",
        "load_sec": round(load_time, 1),
        "infer_sec": round(infer_time, 1),
        "rtf": round(infer_time / CLIP_SEC, 3),
        "text": full_text.strip(),
        "num_segments": len(segments),
        "segments": segments,
    }


def main():
    clip, sr, clip_path = load_clip()
    results = []

    # Run benchmarks sequentially (memory constrained)
    r1 = bench_qwen3(clip, sr)
    results.append(r1)
    print(f"  Load: {r1['load_sec']}s | Infer: {r1['infer_sec']}s | RTF: {r1['rtf']}")
    print(f"  Text (前100字): {r1['text'][:100]}")

    r2 = bench_mlx(clip_path)
    results.append(r2)
    print(f"  Load: {r2['load_sec']}s | Infer: {r2['infer_sec']}s | RTF: {r2['rtf']}")
    print(f"  Text (前100字): {r2['text'][:100]}")

    r3 = bench_faster_whisper(clip_path)
    results.append(r3)
    print(f"  Load: {r3['load_sec']}s | Infer: {r3['infer_sec']}s | RTF: {r3['rtf']}")
    print(f"  Text (前100字): {r3['text'][:100]}")

    # Save results
    out_path = OUT_DIR / "benchmark_results.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n結果已儲存 → {out_path}")

    # Summary table
    print("\n" + "=" * 70)
    print(f"{'Engine':<35} {'Load':>6} {'Infer':>7} {'RTF':>6} {'Segs':>5}")
    print("-" * 70)
    for r in results:
        print(f"{r['engine']:<35} {r['load_sec']:>5}s {r['infer_sec']:>6}s {r['rtf']:>6} {r['num_segments']:>5}")
    print("=" * 70)


if __name__ == "__main__":
    main()
