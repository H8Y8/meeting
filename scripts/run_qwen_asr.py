"""Step 4. Qwen3-ASR — 含 contextual biasing + chunk loop

qwen-asr 0.0.6 API:
  - transcribe() returns List[ASRTranscription]
  - ASRTranscription: .language, .text, .time_stamps (ForcedAlignResult | None)
  - ForcedAlignResult: .items -> List[ForcedAlignItem]
  - ForcedAlignItem: .text, .start_time (seconds), .end_time (seconds)

Library 內建 chunking (forced alignment 上限 180 秒),但為了 16GB 記憶體安全,
仍用 VAD chunk 逐段餵入。
"""

import json
import sys
import yaml
import torch
import soundfile as sf
from pathlib import Path
from qwen_asr import Qwen3ASRModel


def build_context_string(cfg: dict) -> str:
    parts = []
    if cfg.get("meeting_topic"):
        parts.append(f"會議主題：{cfg['meeting_topic']}")
    if cfg.get("participants"):
        parts.append("與會者：" + "、".join(cfg["participants"]))
    if cfg.get("key_terms"):
        parts.append("關鍵術語：" + "、".join(cfg["key_terms"]))
    return "；".join(parts)


def run_asr(wav_path: str, vad_json: str, context_yaml: str, out_path: str):
    device = "mps" if torch.backends.mps.is_available() else "cpu"

    with open(context_yaml, encoding="utf-8") as f:
        context_cfg = yaml.safe_load(f)
    context_str = build_context_string(context_cfg)

    with open(vad_json, encoding="utf-8") as f:
        chunks = json.load(f)["chunks"]

    audio, sr = sf.read(wav_path)
    assert sr == 16000, "Expect 16kHz mono wav"

    model = Qwen3ASRModel.from_pretrained(
        "Qwen/Qwen3-ASR-1.7B",
        forced_aligner="Qwen/Qwen3-ForcedAligner-0.6B",
        forced_aligner_kwargs=dict(dtype=torch.bfloat16, device_map=device),
        max_inference_batch_size=4,
        max_new_tokens=512,
        dtype=torch.bfloat16,
        device_map=device,
    )

    all_segments = []
    for i, ch in enumerate(chunks):
        s_sample = int(ch["start"] * sr)
        e_sample = int(ch["end"] * sr)
        clip = audio[s_sample:e_sample]

        results = model.transcribe(
            audio=(clip, sr),
            language="Chinese",
            context=context_str,
            return_time_stamps=True,
        )
        r = results[0]

        # time_stamps is ForcedAlignResult with .items (List[ForcedAlignItem])
        if r.time_stamps is not None:
            for item in r.time_stamps.items:
                all_segments.append({
                    "start": round(item.start_time + ch["start"], 3),
                    "end":   round(item.end_time + ch["start"], 3),
                    "text":  item.text,
                })
        elif r.text.strip():
            # fallback: no timestamps, use chunk boundaries
            all_segments.append({
                "start": ch["start"],
                "end":   ch["end"],
                "text":  r.text.strip(),
            })

        print(f"  chunk {i+1}/{len(chunks)} done")

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"segments": all_segments, "language": "Chinese"}, f, ensure_ascii=False, indent=2)
    print(f"ASR 完成，共 {len(all_segments)} segments → {out_path}")

    # 釋放記憶體
    del model
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()


if __name__ == "__main__":
    if len(sys.argv) != 5:
        print("用法: python run_qwen_asr.py <wav> <vad_json> <context_yaml> <out_json>")
        sys.exit(1)
    run_asr(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])
