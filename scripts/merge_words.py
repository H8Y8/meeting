"""Step 4.5. 字元級 → 詞/片語級合併

將 Forced Aligner 輸出的單字 segments 依時間鄰近合併為詞/片語。
規則：相鄰 segment 間隔 < GAP_THRESHOLD 就合併，直到片語長度達上限。
"""

import json
import sys
from pathlib import Path

GAP_THRESHOLD = 0.35  # seconds: max gap to merge
MAX_PHRASE_LEN = 15   # characters: max phrase length before forced break


def merge_characters_to_phrases(segments):
    if not segments:
        return []

    phrases = []
    cur = {
        "start": segments[0]["start"],
        "end": segments[0]["end"],
        "text": segments[0]["text"],
    }

    for seg in segments[1:]:
        gap = seg["start"] - cur["end"]
        new_len = len(cur["text"]) + len(seg["text"])

        if gap <= GAP_THRESHOLD and new_len <= MAX_PHRASE_LEN:
            cur["end"] = max(cur["end"], seg["end"])
            cur["text"] += seg["text"]
        else:
            phrases.append(cur)
            cur = {
                "start": seg["start"],
                "end": seg["end"],
                "text": seg["text"],
            }

    phrases.append(cur)
    return phrases


def main(in_path, out_path):
    data = json.load(open(in_path, encoding="utf-8"))
    segments = data["segments"]
    phrases = merge_characters_to_phrases(segments)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"segments": phrases}, f, ensure_ascii=False, indent=2)

    print(f"merge_words: {len(segments)} chars → {len(phrases)} phrases")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python merge_words.py <asr_json> <out_json>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2])
