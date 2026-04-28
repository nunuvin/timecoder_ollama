"""Audio extraction for the video topic timecode pipeline."""

from __future__ import annotations

import subprocess
from pathlib import Path


def extract_audio(
    video_path: str | Path,
    output_path: str | Path,
    ffmpeg_executable: str = "ffmpeg",
    sample_rate: int = 16000,
    channels: int = 1,
) -> Path:
    """Extract a mono WAV track from an MP4 using local ffmpeg."""

    source = Path(video_path)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    command = [
        ffmpeg_executable,
        "-y",
        "-i",
        str(source),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        str(target),
    ]

    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "ffmpeg failed to extract audio")
    return target