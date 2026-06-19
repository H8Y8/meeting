"""Step 2. 音檔前處理 — 轉 16kHz 單聲道 + loudnorm 音量正規化"""

import subprocess
import sys
from pathlib import Path


def convert_to_16k_mono_wav(input_path: str, output_path: str):
    """
    使用 FFmpeg 將任何音檔轉為 16kHz / 單聲道 / 16-bit PCM WAV,
    並套用 loudnorm 降低音量差異帶來的 ASR 品質波動。
    """
    input_file = Path(input_path)
    output_file = Path(output_path)

    if not input_file.exists():
        print(f"錯誤：找不到輸入檔案 {input_file}")
        sys.exit(1)

    output_file.parent.mkdir(parents=True, exist_ok=True)

    command = [
        "ffmpeg",
        "-i", str(input_file),
        "-af", "loudnorm=I=-16:LRA=11:TP=-1.5",  # EBU R128 正規化
        "-ar", "16000",
        "-ac", "1",
        "-c:a", "pcm_s16le",
        "-y",
        str(output_file),
    ]

    try:
        subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        print(f"音檔轉換成功：{output_file}")
        return str(output_file)
    except subprocess.CalledProcessError as e:
        print(f"轉換失敗：{e.stderr.decode('utf-8')}")
        sys.exit(1)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python preprocess_audio.py <input_audio> <output_wav>")
        sys.exit(1)
    convert_to_16k_mono_wav(sys.argv[1], sys.argv[2])
