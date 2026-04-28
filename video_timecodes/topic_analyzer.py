"""Topic extraction and change detection for transcript chunks."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .config_loader import AppConfig
from .models import ChunkTopicResult, TranscriptChunk
from .ollama_client import OllamaClient


_PREFIX_RE = re.compile(r"^(topic|theme|title|тема|название темы)\s*[:\-]\s*", re.IGNORECASE)


def normalize_topic(raw_text: str, word_limit: int) -> str:
    """Convert weak-model output into a short stable topic label."""

    cleaned = raw_text.replace("\r", "\n")
    for line in cleaned.split("\n"):
        candidate = line.strip()
        if not candidate:
            continue
        candidate = candidate.lstrip("#*- ").strip()
        candidate = _PREFIX_RE.sub("", candidate)
        candidate = candidate.strip("`\"' ")
        candidate = re.sub(r"\s+", " ", candidate)
        if candidate:
            words = candidate.split()
            return " ".join(words[:word_limit])
    return "Unknown topic"


def build_topic_prompt(chunk: TranscriptChunk, prompt_prefix: str, base_prompt: str, word_limit: int) -> str:
    """Build the prompt used to extract a short topic from a chunk."""

    pieces = [part.strip() for part in [prompt_prefix, base_prompt] if part and part.strip()]
    instruction = "\n\n".join(pieces)
    return (
        f"{instruction}\n\n"
        f"Chunk start: {chunk.start:.2f}\n"
        f"Chunk end: {chunk.end:.2f}\n"
        "Transcript:\n"
        f"{chunk.text}\n\n"
        f"Return only one topic title with at most {word_limit} words."
    )


def build_similarity_prompt(
    prompt_prefix: str,
    similarity_prompt: str,
    previous_topic: str,
    previous_text: str,
    current_topic: str,
    current_text: str,
) -> str:
    """Build a narrow SAME-or-CHANGED comparison prompt."""

    pieces = [part.strip() for part in [prompt_prefix, similarity_prompt] if part and part.strip()]
    instruction = "\n\n".join(pieces)
    return (
        f"{instruction}\n\n"
        f"Previous topic: {previous_topic}\n"
        "Previous transcript excerpt:\n"
        f"{previous_text}\n\n"
        f"Current topic: {current_topic}\n"
        "Current transcript excerpt:\n"
        f"{current_text}\n\n"
        "Respond with exactly one word: SAME or CHANGED."
    )


def _parse_similarity(raw_text: str) -> str:
    normalized = raw_text.strip().upper()
    if normalized.startswith("SAME"):
        return "SAME"
    return "CHANGED"


def analyze_topics(
    chunks: list[TranscriptChunk],
    language_code: str | None,
    config: AppConfig,
    prompt_prefix: str,
    client: OllamaClient,
    progress_callback: Callable[[int, int, ChunkTopicResult], None] | None = None,
    debug_callback: Callable[[dict[str, Any]], None] | None = None,
) -> list[ChunkTopicResult]:
    """Analyze chunks sequentially and mark topic changes."""

    selected_model = config.model_for_language(language_code)
    results: list[ChunkTopicResult] = []
    previous_result: ChunkTopicResult | None = None
    total_chunks = len(chunks)

    for chunk in chunks:
        prompt = build_topic_prompt(chunk, prompt_prefix, config.prompts.system_prompt, config.prompts.title_word_limit)
        response = client.generate(selected_model, prompt)
        if debug_callback is not None:
            debug_callback(
                {
                    "phase": "topic",
                    "chunk_index": chunk.index,
                    "model_name": selected_model,
                    "command": response.command,
                    "prompt": prompt,
                    "stdout": response.text,
                    "stderr": response.stderr,
                }
            )
        raw_topic = response.text.strip()
        normalized_topic = normalize_topic(raw_topic, config.prompts.title_word_limit)

        changed_from_previous = previous_result is None
        similarity_decision = "INITIAL"
        active_topic = normalized_topic

        if previous_result is not None:
            if normalized_topic.casefold() == previous_result.active_topic.casefold():
                changed_from_previous = False
                similarity_decision = "SAME"
                active_topic = previous_result.active_topic
            else:
                similarity_prompt = build_similarity_prompt(
                    prompt_prefix,
                    config.prompts.similarity_prompt,
                    previous_result.active_topic,
                    previous_result.transcript_text,
                    normalized_topic,
                    chunk.text,
                )
                similarity_response = client.generate(selected_model, similarity_prompt)
                if debug_callback is not None:
                    debug_callback(
                        {
                            "phase": "similarity",
                            "chunk_index": chunk.index,
                            "model_name": selected_model,
                            "command": similarity_response.command,
                            "prompt": similarity_prompt,
                            "stdout": similarity_response.text,
                            "stderr": similarity_response.stderr,
                        }
                    )
                similarity_decision = _parse_similarity(similarity_response.text)
                if similarity_decision == "SAME":
                    changed_from_previous = False
                    active_topic = previous_result.active_topic

        result = ChunkTopicResult(
            chunk_index=chunk.index,
            start=chunk.start,
            end=chunk.end,
            segment_indices=chunk.segment_indices,
            transcript_text=chunk.text,
            model_name=selected_model,
            raw_topic=raw_topic,
            normalized_topic=normalized_topic,
            active_topic=active_topic,
            changed_from_previous=changed_from_previous,
            similarity_decision=similarity_decision,
        )
        results.append(result)
        previous_result = result
        if progress_callback is not None:
            progress_callback(len(results), total_chunks, result)

    return results