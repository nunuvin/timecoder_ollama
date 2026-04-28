"""Subprocess entrypoint for stable faster-whisper transcription."""

from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Internal transcription worker")
    parser.add_argument("--audio", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--compute-type", required=True)
    parser.add_argument("--language")
    parser.add_argument("--result-file", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run faster-whisper and persist normalized results before process teardown."""

    args = _build_parser().parse_args(argv)

    warnings.filterwarnings(
        "ignore",
        message="pkg_resources is deprecated as an API.*",
        category=UserWarning,
    )

    from faster_whisper import WhisperModel

    model = WhisperModel(args.model, device=args.device, compute_type=args.compute_type)
    segments_iter, info = model.transcribe(
        args.audio,
        language=args.language or None,
        task="transcribe",
    )

    audio_duration = getattr(info, "audio_duration", None)
    segments: list[dict[str, object]] = []
    for index, segment in enumerate(segments_iter):
        item = {
            "index": index,
            "start": float(segment.start),
            "end": float(segment.end),
            "text": (segment.text or "").strip(),
        }
        segments.append(item)
        if audio_duration:
            progress = min(float(item["end"]) / float(audio_duration), 1.0)
            print(f"PROGRESS|{progress:.6f}|segment {index + 1}", flush=True)

    payload = {
        "segments": segments,
        "detected_language": getattr(info, "language", None),
        "audio_duration": audio_duration,
    }
    Path(args.result_file).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"PROGRESS|1.000000|{len(segments)} segments", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())