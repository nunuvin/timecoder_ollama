"""Artifact rendering for transcript, chunk, and timecode outputs."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .models import ChunkTopicResult, TimelineEntry, TranscriptChunk, TranscriptSegment, TranscriptionResult


def seconds_to_hhmmss(value: float) -> str:
    """Format seconds as HH:MM:SS for readable timecodes."""

    total_seconds = max(int(value), 0)
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    return f"{hours:02}:{minutes:02}:{seconds:02}"


def build_timeline(topic_results: list[ChunkTopicResult]) -> list[TimelineEntry]:
    """Merge consecutive chunk results that resolve to the same active topic."""

    if not topic_results:
        return []

    entries: list[TimelineEntry] = []
    current = TimelineEntry(
        start=topic_results[0].start,
        end=topic_results[0].end,
        topic=topic_results[0].active_topic,
        chunk_indices=[topic_results[0].chunk_index],
    )

    for result in topic_results[1:]:
        if result.active_topic == current.topic:
            current.end = result.end
            current.chunk_indices.append(result.chunk_index)
            continue

        entries.append(current)
        current = TimelineEntry(
            start=result.start,
            end=result.end,
            topic=result.active_topic,
            chunk_indices=[result.chunk_index],
        )

    entries.append(current)
    return entries


def write_json(path: str | Path, payload: object) -> Path:
    """Write JSON with UTF-8 encoding and stable indentation."""

    target = Path(path)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def write_text(path: str | Path, text: str) -> Path:
    """Write plain text with UTF-8 encoding."""

    target = Path(path)
    target.write_text(text, encoding="utf-8")
    return target


def serialize_transcription(result: TranscriptionResult) -> dict[str, object]:
    """Convert transcription results into JSON-serializable data."""

    return {
        "detected_language": result.detected_language,
        "audio_duration": result.audio_duration,
        "segments": [asdict(segment) for segment in result.segments],
    }


def serialize_chunks(chunks: list[TranscriptChunk]) -> list[dict[str, object]]:
    """Convert chunks into JSON-serializable data."""

    return [asdict(chunk) for chunk in chunks]


def serialize_topic_results(results: list[ChunkTopicResult]) -> list[dict[str, object]]:
    """Convert per-chunk topic analysis into JSON-serializable data."""

    return [asdict(result) for result in results]


def serialize_topic_changes(results: list[ChunkTopicResult]) -> list[dict[str, object]]:
    """Return only the chunk entries that start a new topic range."""

    return [asdict(result) for result in results if result.changed_from_previous]


def serialize_timeline(entries: list[TimelineEntry]) -> list[dict[str, object]]:
    """Convert final timeline entries into JSON-serializable data."""

    return [asdict(entry) for entry in entries]


def render_transcript_text(segments: list[TranscriptSegment]) -> str:
    """Render transcript segments as readable timestamped text."""

    return "\n".join(
        f"[{seconds_to_hhmmss(segment.start)} - {seconds_to_hhmmss(segment.end)}] {segment.text}"
        for segment in segments
    )


def render_timecodes(entries: list[TimelineEntry]) -> str:
    """Render final timecodes as a readable text summary."""

    return "\n".join(
        f"{seconds_to_hhmmss(entry.start)} to {seconds_to_hhmmss(entry.end)} {entry.topic}"
        for entry in entries
    )


def render_topic_changes(results: list[ChunkTopicResult]) -> str:
    """Render topic change points as a readable text log."""

    return "\n".join(
        f"{seconds_to_hhmmss(result.start)} changed to {result.active_topic}"
        for result in results
        if result.changed_from_previous
    )