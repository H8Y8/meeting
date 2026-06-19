"""Step 8. 合併同講者連續片段為發言輪次"""

import json
import sys
from pathlib import Path

MAX_GAP_SEC = 1.5


def merge_turns(segments):
    if not segments:
        return []

    turns = []
    cur = dict(segments[0])
    cur["text"] = cur["text"].strip()
    cur_confidences = [cur.get("assign_confidence", "OK")]

    for seg in segments[1:]:
        gap = seg["start"] - cur["end"]
        if seg["speaker"] == cur["speaker"] and gap <= MAX_GAP_SEC:
            cur["end"] = seg["end"]
            cur["text"] = (cur["text"] + " " + seg["text"].strip()).strip()
            cur_confidences.append(seg.get("assign_confidence", "OK"))
        else:
            # 若 turn 內任一片段低信心，整個 turn 標為低信心
            cur["assign_confidence"] = (
                "LOW_CONFIDENCE" if "LOW_CONFIDENCE" in cur_confidences else "OK"
            )
            turns.append(cur)
            cur = dict(seg)
            cur["text"] = cur["text"].strip()
            cur_confidences = [cur.get("assign_confidence", "OK")]

    cur["assign_confidence"] = (
        "LOW_CONFIDENCE" if "LOW_CONFIDENCE" in cur_confidences else "OK"
    )
    turns.append(cur)
    return turns


def main(named_json: str, out_path: str):
    data = json.load(open(named_json, encoding="utf-8"))
    turns = merge_turns(data["segments"])

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"segments": turns}, f, ensure_ascii=False, indent=2)
    print(f"merged {len(data['segments'])} segs → {len(turns)} turns")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python merge_turns.py <named_json> <out_json>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2])
