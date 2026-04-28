"""Chunk transcript segments while preserving exact timestamps."""

from __future__ import annotations

from .models import TranscriptChunk, TranscriptSegment


def _build_chunk(index: int, segments: list[TranscriptSegment]) -> TranscriptChunk:
    text = "\n".join(segment.text for segment in segments if segment.text).strip()
    return TranscriptChunk(
        index=index,
        start=segments[0].start,
        end=segments[-1].end,
        segment_indices=[segment.index for segment in segments],
        text=text,
    )


def chunk_by_seconds(segments: list[TranscriptSegment], seconds_per_chunk: int) -> list[TranscriptChunk]:
    """Group segments into fixed-time windows using their start timestamps."""

    if not segments:
        return []

    buckets: dict[int, list[TranscriptSegment]] = {}
    for segment in segments:
        bucket_index = int(segment.start // seconds_per_chunk)
        buckets.setdefault(bucket_index, []).append(segment)

    return [_build_chunk(index, buckets[key]) for index, key in enumerate(sorted(buckets))]


def chunk_by_segment_count(segments: list[TranscriptSegment], segments_per_chunk: int) -> list[TranscriptChunk]:
    """Group segments into fixed-size contiguous batches."""

    if not segments:
        return []

    chunks: list[TranscriptChunk] = []
    for offset in range(0, len(segments), segments_per_chunk):
        chunk_segments = segments[offset : offset + segments_per_chunk]
        chunks.append(_build_chunk(len(chunks), chunk_segments))
    return chunks


def build_chunks(segments: list[TranscriptSegment], mode: str, seconds_per_chunk: int, segments_per_chunk: int) -> list[TranscriptChunk]:
    """Create chunks according to the configured strategy."""

    if mode in {"segments", "fragments"}:
        return chunk_by_segment_count(segments, segments_per_chunk)
    return chunk_by_seconds(segments, seconds_per_chunk)