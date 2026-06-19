"""Step 7. 講者名稱映射 — SPEAKER_XX → 真實姓名"""

import json
import sys
import yaml
from pathlib import Path


def map_speakers(aligned_json: str, mapping_yaml: str, out_path: str):
    with open(mapping_yaml, encoding="utf-8") as f:
        mapping = yaml.safe_load(f) or {}

    data = json.load(open(aligned_json, encoding="utf-8"))
    for seg in data["segments"]:
        seg["speaker_id"] = seg["speaker"]
        seg["speaker"] = mapping.get(seg["speaker"], seg["speaker"])

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"named → {out_path}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("用法: python map_speakers.py <aligned_json> <speakers_yaml> <out_json>")
        sys.exit(1)
    map_speakers(sys.argv[1], sys.argv[2], sys.argv[3])
