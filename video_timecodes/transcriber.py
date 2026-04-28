"""Whisper transcription isolated in a worker process for runtime stability."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from .config_loader import WhisperConfig
from .models import TranscriptSegment, TranscriptionResult


def _deserialize_result(payload: dict[str, object]) -> TranscriptionResult:
    """Convert worker JSON output into normalized application models."""

    raw_segments = payload.get("segments", [])
    if not isinstance(raw_segments, list):
        raise RuntimeError("Whisper worker returned an invalid transcript payload")

    segments = [
        TranscriptSegment(
            index=int(segment["index"]),
            start=float(segment["start"]),
            end=float(segment["end"]),
            text=str(segment["text"]),
        )
        for segment in raw_segments
    ]
    detected_language = payload.get("detected_language")
    audio_duration = payload.get("audio_duration")
    return TranscriptionResult(
        segments=segments,
        detected_language=str(detected_language) if detected_language is not None else None,
        audio_duration=float(audio_duration) if audio_duration is not None else None,
    )


def transcribe_audio(
    audio_path: str,
    config: WhisperConfig,
    language_override: str | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> TranscriptionResult:
    """Transcribe audio by delegating the unstable runtime to a worker process."""

    with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as handle:
        result_path = Path(handle.name)

    command = [
        sys.executable,
        "-m",
        "video_timecodes.transcription_worker",
        "--audio",
        audio_path,
        "--model",
        config.model,
        "--device",
        config.device,
        "--compute-type",
        config.compute_type,
        "--result-file",
        str(result_path),
    ]
    if language_override or config.language:
        command.extend(["--language", language_override or config.language or ""])

    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    stdout_lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    stderr_lines = [line.strip() for line in completed.stderr.splitlines() if line.strip()]

    if progress_callback is not None:
        for line in stdout_lines:
            if not line.startswith("PROGRESS|"):
                continue
            _, raw_ratio, detail = line.split("|", 2)
            progress_callback(float(raw_ratio), detail)

    if not result_path.exists():
        error_text = "\n".join(stderr_lines) or "Whisper worker did not write a transcript result"
        raise RuntimeError(error_text)

    try:
        payload = json.loads(result_path.read_text(encoding="utf-8"))
    finally:
        result_path.unlink(missing_ok=True)

    result = _deserialize_result(payload)
    if progress_callback is not None and not result.segments:
        progress_callback(1.0, "0 segments")

    if completed.returncode != 0 and not result.segments:
        error_text = "\n".join(stderr_lines) or "Whisper worker exited before producing transcript segments"
        raise RuntimeError(error_text)

    return result