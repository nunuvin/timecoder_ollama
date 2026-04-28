"""Core data structures for the video topic timecode pipeline."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class TranscriptSegment:
    """A Whisper transcript segment with stable ordering and timestamps."""

    index: int
    start: float
    end: float
    text: str


@dataclass(slots=True)
class TranscriptionResult:
    """Normalized transcript output returned by the transcription stage."""

    segments: list[TranscriptSegment]
    detected_language: str | None
    audio_duration: float | None


@dataclass(slots=True)
class TranscriptChunk:
    """A contiguous, timestamp-preserving window of transcript text."""

    index: int
    start: float
    end: float
    segment_indices: list[int]
    text: str


@dataclass(slots=True)
class ChunkTopicResult:
    """The per-chunk topic decision produced during analysis."""

    chunk_index: int
    start: float
    end: float
    segment_indices: list[int]
    transcript_text: str
    model_name: str
    raw_topic: str
    normalized_topic: str
    active_topic: str
    changed_from_previous: bool
    similarity_decision: str


@dataclass(slots=True)
class TimelineEntry:
    """A final timecode entry spanning one topic across multiple chunks."""

    start: float
    end: float
    topic: str
    chunk_indices: list[int]