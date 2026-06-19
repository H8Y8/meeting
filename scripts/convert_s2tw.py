"""簡體中文 → 繁體中文 (台灣用字) 轉換，套用於 ASR JSON 輸出"""

import json
import sys
from pathlib import Path
import opencc

cc = opencc.OpenCC("s2tw")


def convert_asr_json(in_path: str, out_path: str):
    data = json.load(open(in_path, encoding="utf-8"))
    for seg in data["segments"]:
        seg["text"] = cc.convert(seg["text"])
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"s2tw 轉換完成 → {out_path}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python convert_s2tw.py <input_json> <output_json>")
        sys.exit(1)
    convert_asr_json(sys.argv[1], sys.argv[2])
