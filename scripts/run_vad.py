"""Step 3. VAD 切片 — 用 silero-vad 以靜音邊界切出 20–40 秒 chunk"""

import json
import sys
import torch
import soundfile as sf
from pathlib import Path
from silero_vad import load_silero_vad, read_audio, get_speech_timestamps

MAX_CHUNK_SEC = 35.0     # 單片段最長秒數
MIN_CHUNK_SEC = 3.0      # 太短的不值得切
OVERLAP_SEC = 1.5        # 前後 overlap 避免字被截


def build_chunks(speech_ts, sr, audio_len_samples):
    """將 VAD 給的語音區段合併成不超過 MAX_CHUNK_SEC 的推論單位。"""
    chunks = []
    cur_start = None
    cur_end = None

    for seg in speech_ts:
        s = seg["start"] / sr
        e = seg["end"] / sr

        if cur_start is None:
            cur_start, cur_end = s, e
            continue

        # 若加入此段會超過上限,就先 flush
        if e - cur_start > MAX_CHUNK_SEC:
            chunks.append((cur_start, cur_end))
            cur_start, cur_end = s, e
        else:
            cur_end = e

    if cur_start is not None:
        chunks.append((cur_start, cur_end))

    # 加 overlap,避免字被截斷
    audio_len_sec = audio_len_samples / sr
    padded = []
    for s, e in chunks:
        ps = max(0.0, s - OVERLAP_SEC / 2)
        pe = min(audio_len_sec, e + OVERLAP_SEC / 2)
        if pe - ps >= MIN_CHUNK_SEC:
            padded.append({"start": round(ps, 3), "end": round(pe, 3)})

    return padded


def run_vad(wav_path: str, out_path: str):
    model = load_silero_vad()
    wav = read_audio(wav_path, sampling_rate=16000)
    speech_ts = get_speech_timestamps(wav, model, sampling_rate=16000)
    chunks = build_chunks(speech_ts, sr=16000, audio_len_samples=len(wav))

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"chunks": chunks}, f, ensure_ascii=False, indent=2)
    print(f"切出 {len(chunks)} 個 chunk → {out_path}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python run_vad.py <input_wav> <output_json>")
        sys.exit(1)
    run_vad(sys.argv[1], sys.argv[2])
