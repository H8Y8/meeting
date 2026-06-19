"""Step 5. pyannote 語者分離 — 加 num_speakers 提示

pyannote.audio 4.x returns DiarizeOutput with:
  .speaker_diarization (Annotation) — may contain overlapping speech
  .exclusive_speaker_diarization (Annotation) — no overlap, 適合對齊 ASR
若 pipeline 以 legacy 模式回傳 Annotation,則直接使用。
"""

import argparse
import json
import os
import torch
from pathlib import Path
from dotenv import load_dotenv
from pyannote.audio import Pipeline
from pyannote.core import Annotation

load_dotenv()


def run_pyannote(wav_path: str, out_path: str, num_speakers: int | None = None,
                  min_speakers: int | None = None, max_speakers: int | None = None):
    pipeline = Pipeline.from_pretrained(
        "pyannote/speaker-diarization-community-1",
        token=os.environ["HF_TOKEN"],
    )

    # MPS 優先，若算子不支援則退回 CPU
    try:
        device = torch.device("mps") if torch.backends.mps.is_available() else torch.device("cpu")
        pipeline.to(device)
    except Exception as e:
        print(f"MPS 不支援，退回 CPU: {e}")
        pipeline.to(torch.device("cpu"))

    kwargs = {}
    if num_speakers is not None and num_speakers > 0:
        kwargs["num_speakers"] = num_speakers
        print(f"指定講者數量: {num_speakers}")
    else:
        # Auto-detect with optional range hints
        if min_speakers is not None and min_speakers > 0:
            kwargs["min_speakers"] = min_speakers
        if max_speakers is not None and max_speakers > 0:
            kwargs["max_speakers"] = max_speakers
        hint = ""
        if kwargs:
            hint = f" (範圍: {kwargs})"
        print(f"自動偵測講者數量{hint}")

    output = pipeline(wav_path, **kwargs)

    # pyannote 4.x returns DiarizeOutput; legacy mode returns Annotation
    if isinstance(output, Annotation):
        annotation = output
    else:
        annotation = output.exclusive_speaker_diarization

    segments = []
    for turn, _, speaker in annotation.itertracks(yield_label=True):
        segments.append({
            "start": round(turn.start, 3),
            "end": round(turn.end, 3),
            "speaker": speaker,
        })

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"segments": segments}, f, ensure_ascii=False, indent=2)
    print(f"diarization 完成，共 {len(segments)} segments → {out_path}")

    # Report detected speakers
    speakers = set(s["speaker"] for s in segments)
    print(f"偵測到 {len(speakers)} 位講者: {', '.join(sorted(speakers))}")

    del pipeline
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("wav_path")
    parser.add_argument("out_path")
    parser.add_argument("--num-speakers", type=int, default=None,
                        help="精確指定講者數量 (0 或省略=自動偵測)")
    parser.add_argument("--min-speakers", type=int, default=2,
                        help="最少講者數量 (自動偵測時使用, 預設 2)")
    parser.add_argument("--max-speakers", type=int, default=10,
                        help="最多講者數量 (自動偵測時使用, 預設 10)")
    args = parser.parse_args()
    run_pyannote(args.wav_path, args.out_path, args.num_speakers,
                 args.min_speakers, args.max_speakers)
