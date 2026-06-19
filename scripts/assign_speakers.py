"""Step 6. Overlap Assignment — 將 ASR segment 指派給 speaker

處理 forced aligner 產出的 character-level timestamps (中文常有 zero-duration 的點狀時間戳)：
  1. 對有長度的 segment,用時間重疊最大原則
  2. 對 zero/near-zero duration 的 segment,用 midpoint 落入哪個 diarization segment
  3. Fallback: 找最近的 diarization segment（容忍 1.0s gap）
  4. 鄰居繼承: 剩餘 UNKNOWN 從前後已知 speaker 繼承
"""

import json
import sys
from pathlib import Path

NEAREST_TOLERANCE = 1.0  # seconds: fallback to nearest diar segment within this gap


def overlap(a_start, a_end, b_start, b_end):
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def _find_nearest_diar(midpoint, diar_sorted):
    """Find nearest diarization segment within NEAREST_TOLERANCE."""
    best_dist = float("inf")
    best_speaker = None
    for d in diar_sorted:
        if d["start"] > midpoint + NEAREST_TOLERANCE + 1.0:
            break
        dist = min(abs(d["start"] - midpoint), abs(d["end"] - midpoint))
        if midpoint >= d["start"] and midpoint <= d["end"]:
            return d["speaker"], 0.0
        if dist < best_dist:
            best_dist = dist
            best_speaker = d["speaker"]
    if best_dist <= NEAREST_TOLERANCE and best_speaker:
        return best_speaker, best_dist
    return None, best_dist


def assign_speaker(asr_segments, diar_segments, min_ratio=0.35):
    diar_sorted = sorted(diar_segments, key=lambda d: d["start"])

    aligned = []
    for seg in asr_segments:
        seg_dur = seg["end"] - seg["start"]
        best_speaker = "UNKNOWN"
        best_overlap = 0.0
        confidence = "LOW_CONFIDENCE"

        if seg_dur < 0.01:
            # Point-like segment: containment check then nearest fallback
            midpoint = (seg["start"] + seg["end"]) / 2
            for d in diar_sorted:
                if d["start"] <= midpoint <= d["end"]:
                    best_speaker = d["speaker"]
                    best_overlap = seg_dur or 0.001
                    confidence = "OK"
                    break
                if d["start"] > midpoint + NEAREST_TOLERANCE + 1.0:
                    break

            # Fallback: nearest diar segment
            if best_speaker == "UNKNOWN":
                nearest_spk, dist = _find_nearest_diar(midpoint, diar_sorted)
                if nearest_spk:
                    best_speaker = nearest_spk
                    confidence = "OK" if dist < 0.3 else "LOW_CONFIDENCE"

            aligned.append({
                **seg,
                "speaker": best_speaker,
                "overlap_seconds": round(best_overlap, 3),
                "overlap_ratio": 1.0 if best_speaker != "UNKNOWN" else 0.0,
                "assign_confidence": confidence,
            })
        else:
            # Normal segment: overlap-based assignment
            seg_len = max(seg_dur, 1e-6)
            for d in diar_sorted:
                if d["end"] < seg["start"] - 1.0:
                    continue
                if d["start"] > seg["end"] + 1.0:
                    break
                ov = overlap(seg["start"], seg["end"], d["start"], d["end"])
                if ov > best_overlap:
                    best_overlap = ov
                    best_speaker = d["speaker"]

            ratio = best_overlap / seg_len
            confidence = "LOW_CONFIDENCE" if ratio < min_ratio else "OK"

            # Fallback for short segments with no overlap
            if best_speaker == "UNKNOWN" and seg_dur < 0.5:
                midpoint = (seg["start"] + seg["end"]) / 2
                nearest_spk, dist = _find_nearest_diar(midpoint, diar_sorted)
                if nearest_spk:
                    best_speaker = nearest_spk
                    confidence = "OK" if dist < 0.3 else "LOW_CONFIDENCE"

            aligned.append({
                **seg,
                "speaker": best_speaker,
                "overlap_seconds": round(best_overlap, 3),
                "overlap_ratio": round(ratio, 3),
                "assign_confidence": confidence,
            })

    # Pass 2: neighbor inheritance for remaining UNKNOWN
    for i, seg in enumerate(aligned):
        if seg["speaker"] != "UNKNOWN":
            continue
        # Look backward then forward for nearest known speaker
        for direction in (-1, 1):
            j = i + direction
            while 0 <= j < len(aligned):
                if aligned[j]["speaker"] != "UNKNOWN":
                    gap = abs(seg["start"] - aligned[j]["end"]) if direction == -1 else abs(aligned[j]["start"] - seg["end"])
                    if gap < 2.0:
                        seg["speaker"] = aligned[j]["speaker"]
                        seg["assign_confidence"] = "LOW_CONFIDENCE"
                    break
                j += direction
            if seg["speaker"] != "UNKNOWN":
                break

    return aligned


def main(asr_json, diar_json, out_path):
    asr = json.load(open(asr_json, encoding="utf-8"))["segments"]
    diar = json.load(open(diar_json, encoding="utf-8"))["segments"]
    aligned = assign_speaker(asr, diar)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"segments": aligned}, f, ensure_ascii=False, indent=2)
    print(f"aligned → {out_path}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("用法: python assign_speakers.py <asr_json> <diar_json> <out_json>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2], sys.argv[3])
