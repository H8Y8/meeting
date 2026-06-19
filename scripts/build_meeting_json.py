"""Step 9. 產出 meeting.json — 下游 LLM 分析的唯一契約介面"""

import json
import sys
import yaml
from datetime import datetime, timezone, timedelta
from pathlib import Path


def build_meeting_json(merged_json: str, context_yaml: str, audio_file: str, out_path: str):
    with open(merged_json, encoding="utf-8") as f:
        data = json.load(f)

    with open(context_yaml, encoding="utf-8") as f:
        ctx = yaml.safe_load(f)

    tz = timezone(timedelta(hours=8))
    meeting = {
        "meta": {
            "audio_file": Path(audio_file).name,
            "language": "Chinese",
            "generated_at": datetime.now(tz).isoformat(),
            "participants": ctx.get("participants", []),
            "topic": ctx.get("meeting_topic", ""),
        },
        "segments": data["segments"],
    }

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(meeting, f, ensure_ascii=False, indent=2)
    print(f"meeting.json → {out_path}")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        print("用法: python build_meeting_json.py <merged_json> <context_yaml> <audio_file> <out_json>")
        sys.exit(1)
    build_meeting_json(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])
