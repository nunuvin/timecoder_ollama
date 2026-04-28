"""Configuration loading for the video topic timecode pipeline.

The config format is JSON with support for both line comments introduced by
"#" and block comments wrapped in "/* ... */".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _strip_json_comments(text: str) -> str:
    """Remove # and /* */ comments while preserving quoted strings."""

    result: list[str] = []
    index = 0
    in_string = False
    escape = False
    block_comment = False
    line_comment = False

    while index < len(text):
        char = text[index]
        next_char = text[index + 1] if index + 1 < len(text) else ""

        if block_comment:
            if char == "*" and next_char == "/":
                block_comment = False
                index += 2
                continue
            index += 1
            continue

        if line_comment:
            if char == "\n":
                line_comment = False
                result.append(char)
            index += 1
            continue

        if in_string:
            result.append(char)
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            index += 1
            continue

        if char == '"':
            in_string = True
            result.append(char)
            index += 1
            continue

        if char == "#":
            line_comment = True
            index += 1
            continue

        if char == "/" and next_char == "*":
            block_comment = True
            index += 2
            continue

        result.append(char)
        index += 1

    return "".join(result)


@dataclass(slots=True)
class WhisperConfig:
    """Runtime configuration for local Whisper transcription."""

    model: str
    device: str
    compute_type: str
    language: str | None


@dataclass(slots=True)
class OllamaConfig:
    """Runtime configuration for local Ollama calls."""

    executable: str
    timeout_seconds: int
    language_models: dict[str, str]
    fallback_model: str


@dataclass(slots=True)
class ChunkingConfig:
    """Runtime configuration for transcript chunking."""

    strategy: str
    mode: str
    seconds_per_chunk: int
    segments_per_chunk: int


@dataclass(slots=True)
class PromptConfig:
    """Runtime configuration for topic prompts."""

    system_prompt: str
    similarity_prompt: str
    title_word_limit: int


@dataclass(slots=True)
class OutputConfig:
    """Runtime configuration for generated artifacts."""

    keep_temp_audio: bool
    keep_intermediate_json: bool
    output_dir: str


@dataclass(slots=True)
class AppConfig:
    """Validated application configuration."""

    whisper: WhisperConfig
    ollama: OllamaConfig
    chunking: ChunkingConfig
    prompts: PromptConfig
    output: OutputConfig

    def model_for_language(self, language_code: str | None) -> str:
        """Return the configured Ollama model for a Whisper language code."""

        normalized = (language_code or "").strip().lower()
        if normalized in self.ollama.language_models:
            return self.ollama.language_models[normalized]

        primary_subtag = normalized.split("-", 1)[0] if normalized else ""
        if primary_subtag in self.ollama.language_models:
            return self.ollama.language_models[primary_subtag]

        return self.ollama.fallback_model


def _expect_dict(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"Expected '{field_name}' to be an object")
    return value


def _expect_int(value: Any, field_name: str) -> int:
    if not isinstance(value, int):
        raise ValueError(f"Expected '{field_name}' to be an integer")
    return value


def _expect_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"Expected '{field_name}' to be a boolean")
    return value


def _expect_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Expected '{field_name}' to be a string")
    return value


def _expect_optional_str(value: Any, field_name: str) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise ValueError(f"Expected '{field_name}' to be a string or null")


def _expect_str_mapping(value: Any, field_name: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError(f"Expected '{field_name}' to be an object")

    mapping: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ValueError(f"Expected '{field_name}' keys to be non-empty strings")
        if not isinstance(raw_value, str) or not raw_value.strip():
            raise ValueError(f"Expected '{field_name}.{raw_key}' to be a non-empty string")
        mapping[raw_key.strip().lower()] = raw_value.strip()
    return mapping


def _validate_chunk_mode(mode: str) -> str:
    if mode not in {"seconds", "segments"}:
        raise ValueError("chunking.mode must be either 'seconds' or 'segments'")
    return mode


def _validate_chunk_strategy(strategy: str) -> str:
    if strategy not in {"both", "seconds", "fragments"}:
        raise ValueError("chunking.strategy must be one of 'both', 'seconds', or 'fragments'")
    return strategy


def _load_language_models(ollama_data: dict[str, Any]) -> dict[str, str]:
    """Load the extensible language-to-model map with legacy key fallback."""

    language_models = ollama_data.get("language_models")
    if language_models is not None:
        return _expect_str_mapping(language_models, "ollama.language_models")

    legacy_mapping: dict[str, str] = {}
    if "english_model" in ollama_data:
        legacy_mapping["en"] = _expect_str(ollama_data.get("english_model"), "ollama.english_model")
    if "russian_model" in ollama_data:
        legacy_mapping["ru"] = _expect_str(ollama_data.get("russian_model"), "ollama.russian_model")
    if not legacy_mapping:
        raise ValueError(
            "Expected 'ollama.language_models' to be an object, or legacy keys 'english_model'/'russian_model' to be present"
        )
    return legacy_mapping


def load_config(config_path: str | Path) -> AppConfig:
    """Load and validate configuration from a JSON-with-comments file."""

    path = Path(config_path)
    raw_text = path.read_text(encoding="utf-8")
    data = json.loads(_strip_json_comments(raw_text))

    whisper_data = _expect_dict(data.get("whisper"), "whisper")
    ollama_data = _expect_dict(data.get("ollama"), "ollama")
    chunking_data = _expect_dict(data.get("chunking"), "chunking")
    prompt_data = _expect_dict(data.get("prompts"), "prompts")
    output_data = _expect_dict(data.get("output"), "output")

    config = AppConfig(
        whisper=WhisperConfig(
            model=_expect_str(whisper_data.get("model"), "whisper.model"),
            device=_expect_str(whisper_data.get("device"), "whisper.device"),
            compute_type=_expect_str(whisper_data.get("compute_type"), "whisper.compute_type"),
            language=_expect_optional_str(whisper_data.get("language"), "whisper.language"),
        ),
        ollama=OllamaConfig(
            executable=_expect_str(ollama_data.get("executable"), "ollama.executable"),
            timeout_seconds=_expect_int(ollama_data.get("timeout_seconds"), "ollama.timeout_seconds"),
            language_models=_load_language_models(ollama_data),
            fallback_model=_expect_str(ollama_data.get("fallback_model"), "ollama.fallback_model"),
        ),
        chunking=ChunkingConfig(
            strategy=_validate_chunk_strategy(_expect_str(chunking_data.get("strategy", "both"), "chunking.strategy")),
            mode=_validate_chunk_mode(_expect_str(chunking_data.get("mode"), "chunking.mode")),
            seconds_per_chunk=_expect_int(chunking_data.get("seconds_per_chunk"), "chunking.seconds_per_chunk"),
            segments_per_chunk=_expect_int(chunking_data.get("segments_per_chunk"), "chunking.segments_per_chunk"),
        ),
        prompts=PromptConfig(
            system_prompt=_expect_str(prompt_data.get("system_prompt"), "prompts.system_prompt"),
            similarity_prompt=_expect_str(prompt_data.get("similarity_prompt"), "prompts.similarity_prompt"),
            title_word_limit=_expect_int(prompt_data.get("title_word_limit"), "prompts.title_word_limit"),
        ),
        output=OutputConfig(
            keep_temp_audio=_expect_bool(output_data.get("keep_temp_audio"), "output.keep_temp_audio"),
            keep_intermediate_json=_expect_bool(output_data.get("keep_intermediate_json"), "output.keep_intermediate_json"),
            output_dir=_expect_str(output_data.get("output_dir"), "output.output_dir"),
        ),
    )

    if config.chunking.seconds_per_chunk <= 0:
        raise ValueError("chunking.seconds_per_chunk must be positive")
    if config.chunking.segments_per_chunk <= 0:
        raise ValueError("chunking.segments_per_chunk must be positive")
    if config.prompts.title_word_limit <= 0:
        raise ValueError("prompts.title_word_limit must be positive")
    if config.ollama.timeout_seconds <= 0:
        raise ValueError("ollama.timeout_seconds must be positive")

    return config