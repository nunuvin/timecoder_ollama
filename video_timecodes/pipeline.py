"""CLI orchestration for the video topic timecode pipeline."""

from __future__ import annotations

import argparse
import logging
import shutil
from dataclasses import replace
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from .audio_extractor import extract_audio
from .chunker import build_chunks
from .config_loader import AppConfig, load_config
from .ollama_client import OllamaClient
from .prereq import format_prereq_report, run_prereq_checks
from .renderers import (
    build_timeline,
    render_topic_changes,
    render_timecodes,
    render_transcript_text,
    serialize_chunks,
    serialize_timeline,
    serialize_topic_changes,
    serialize_topic_results,
    serialize_transcription,
    write_json,
    write_text,
)
from .topic_analyzer import analyze_topics
from .transcriber import transcribe_audio


LOGGER = logging.getLogger("video_timecodes")
FINAL_OUTPUT_SEPARATOR = "-------------------------"


def _normalize_strategy_name(strategy: str) -> str:
    if strategy == "segments":
        return "fragments"
    return strategy


def _strategy_display_name(strategy: str) -> str:
    return "fragments" if strategy == "fragments" else "seconds"


def _parse_strategy_choice(choice: str, strategy_outputs: dict[str, dict[str, object]]) -> str | None:
    """Parse numeric, abbreviated, and full strategy selections."""

    normalized = choice.strip().lower()
    if not normalized:
        return "fragments" if "fragments" in strategy_outputs else None

    aliases = {
        "1": "seconds",
        "2": "fragments",
        "s": "seconds",
        "sec": "seconds",
        "second": "seconds",
        "seconds": "seconds",
        "f": "fragments",
        "frag": "fragments",
        "frags": "fragments",
        "fragment": "fragments",
        "fragments": "fragments",
    }
    resolved = aliases.get(normalized, _normalize_strategy_name(normalized))
    if resolved in strategy_outputs:
        return resolved
    return None


def _format_progress_bar(current: int, total: int, width: int = 24) -> str:
    """Render a compact ASCII progress bar."""

    if total <= 0:
        return "[" + ("-" * width) + "] 0%"
    ratio = max(0.0, min(current / total, 1.0))
    filled = int(round(ratio * width))
    bar = "#" * filled + "-" * (width - filled)
    return f"[{bar}] {int(ratio * 100):3d}%"


def _log_stage(stage_number: int, total_stages: int, title: str, detail: str = "") -> None:
    """Log a stage-level progress marker."""

    bar = _format_progress_bar(stage_number - 1, total_stages)
    suffix = f" | {detail}" if detail else ""
    LOGGER.info("Stage %s/%s %s %s%s", stage_number, total_stages, bar, title, suffix)


def _seconds_to_hhmmss(value: float) -> str:
    total_seconds = max(int(value), 0)
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    return f"{hours:02}:{minutes:02}:{seconds:02}"


def _resolve_whisper_runtime(config: AppConfig, use_gpu: bool | None) -> AppConfig:
    """Apply runtime GPU overrides without requiring config edits."""

    if use_gpu is None:
        return config

    if use_gpu:
        whisper = replace(config.whisper, device="cuda", compute_type="float16")
    else:
        whisper = replace(config.whisper, device="cpu", compute_type="int8")
    return replace(config, whisper=whisper)


def _default_config_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config" / "default.jsonc"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate topic-change timecodes from a local MP4 using Whisper and Ollama.")
    parser.add_argument("video", help="Path to the source MP4 file")
    parser.add_argument("--config", default=str(_default_config_path()), help="Path to a JSON-with-comments config file")
    parser.add_argument(
        "--output-destination",
        "--output-dir",
        dest="output_destination",
        default="outputs",
        help="Root directory where run outputs are written (default: outputs)",
    )
    parser.add_argument("--language", help="Optional Whisper language override, for example en or ru")
    parser.add_argument("--prompt-prefix", default="", help="Prompt text to prepend before configured prompts")
    parser.add_argument("--prompt-file", help="File whose contents are prepended before configured prompts")
    parser.add_argument(
        "--strategy",
        choices=["both", "seconds", "fragments"],
        help="Chunking strategy to run. Default comes from config and should normally be 'both'",
    )
    parser.add_argument("--chunk-mode", choices=["seconds", "segments"], help="Override chunking mode")
    parser.add_argument("--chunk-seconds", type=int, help="Override seconds per chunk")
    parser.add_argument("--chunk-segments", type=int, help="Override segments per chunk")
    parser.add_argument("--ffmpeg-path", default="ffmpeg", help="ffmpeg executable name or full path")
    parser.add_argument("--ollama-timeout-seconds", type=int, help="Override the per-request Ollama timeout in seconds")
    parser.add_argument(
        "--prereq-only",
        action="store_true",
        help="Print the prerequisite report and exit without running the pipeline",
    )
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="Console log level")
    parser.add_argument(
        "--verbose-debug",
        action="store_true",
        help="Print raw Ollama prompts, stdout, and stderr for each model call",
    )
    parser.add_argument(
        "--output",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Print the final timecode list to stdout after the run completes",
    )
    gpu_group = parser.add_mutually_exclusive_group()
    gpu_group.add_argument("--gpu", dest="use_gpu", action="store_true", help="Use GPU for Whisper transcription")
    gpu_group.add_argument("--no-gpu", dest="use_gpu", action="store_false", help="Force CPU for Whisper transcription")
    parser.set_defaults(use_gpu=None)
    return parser


def _load_prompt_prefix(args: argparse.Namespace) -> str:
    if args.prompt_file:
        return Path(args.prompt_file).read_text(encoding="utf-8")
    return args.prompt_prefix


def _apply_overrides(config: AppConfig, args: argparse.Namespace) -> AppConfig:
    resolved_strategy = _normalize_strategy_name(args.strategy or config.chunking.strategy)
    if args.chunk_mode:
        resolved_strategy = _normalize_strategy_name(args.chunk_mode)
    chunking = replace(
        config.chunking,
        strategy=resolved_strategy,
        mode="segments" if resolved_strategy == "fragments" else "seconds",
        seconds_per_chunk=args.chunk_seconds or config.chunking.seconds_per_chunk,
        segments_per_chunk=args.chunk_segments or config.chunking.segments_per_chunk,
    )
    whisper = replace(config.whisper, language=args.language or config.whisper.language)
    ollama = replace(config.ollama, timeout_seconds=args.ollama_timeout_seconds or config.ollama.timeout_seconds)
    output = replace(config.output, output_dir=args.output_destination)
    overridden = replace(config, chunking=chunking, whisper=whisper, ollama=ollama, output=output)
    return _resolve_whisper_runtime(overridden, args.use_gpu)


def _build_run_directory(video_path: Path, output_root: str) -> Path:
    run_directory = Path(output_root) / video_path.stem
    if run_directory.exists():
        shutil.rmtree(run_directory)
    run_directory.mkdir(parents=True, exist_ok=True)
    return run_directory


def _strategy_file_suffix(strategy: str) -> str:
    return "" if strategy not in {"seconds", "fragments"} else f"_{strategy}"


def _should_keep_debug_artifacts(args: argparse.Namespace, config: AppConfig) -> bool:
    """Return true when the run should persist debug-oriented artifacts."""

    return args.verbose_debug or args.log_level == "DEBUG" or config.output.keep_intermediate_json


def _promote_strategy_outputs(source_artifacts: dict[str, Path], run_directory: Path, prefix: str, strategy_name: str) -> dict[str, Path]:
    name_prefix = f"{prefix}_{strategy_name}"
    target_names = {
        "timeline_json": f"{name_prefix}_timecodes.json",
        "timeline_text": f"{name_prefix}_timecodes.txt",
        "topic_changes_json": f"{name_prefix}_topic_changes.json",
        "topic_changes_text": f"{name_prefix}_topic_changes.txt",
        "chunks_json": f"{name_prefix}_chunks.json",
        "chunk_topics_json": f"{name_prefix}_chunk_topics.json",
    }
    promoted: dict[str, Path] = {}
    for key, source_path in source_artifacts.items():
        target_name = target_names.get(key, key)
        target_path = run_directory / target_name
        shutil.copyfile(source_path, target_path)
        promoted[key] = target_path
    return promoted


def _write_strategy_artifacts(
    run_directory: Path,
    strategy: str,
    chunks,
    topic_results,
    timeline,
    keep_intermediate_json: bool,
) -> dict[str, Path]:
    suffix = _strategy_file_suffix(strategy)
    artifacts: dict[str, Path] = {}
    artifacts["timeline_text"] = write_text(run_directory / f"timecodes{suffix}.txt", render_timecodes(timeline))
    if keep_intermediate_json:
        artifacts["timeline_json"] = write_json(run_directory / f"timecodes{suffix}.json", serialize_timeline(timeline))
        artifacts["topic_changes_json"] = write_json(run_directory / f"topic_changes{suffix}.json", serialize_topic_changes(topic_results))
        artifacts["topic_changes_text"] = write_text(run_directory / f"topic_changes{suffix}.txt", render_topic_changes(topic_results))
        artifacts["chunks_json"] = write_json(run_directory / f"chunks{suffix}.json", serialize_chunks(chunks))
        artifacts["chunk_topics_json"] = write_json(run_directory / f"chunk_topics{suffix}.json", serialize_topic_results(topic_results))
    return artifacts


def _select_strategy(
    strategy_outputs: dict[str, dict[str, object]],
    selected_strategy: str | None = None,
) -> str:
    if selected_strategy in strategy_outputs:
        return selected_strategy

    print(FINAL_OUTPUT_SEPARATOR)
    print("Strategy comparison")
    print(FINAL_OUTPUT_SEPARATOR)
    for name, payload in strategy_outputs.items():
        print(f"Strategy: {name}")
        print(FINAL_OUTPUT_SEPARATOR)
        print(payload["timeline_text"] or "(empty)")
        print(FINAL_OUTPUT_SEPARATOR)

    while True:
        try:
            choice = input(
                "Select final strategy [1=seconds, 2=fragments, s/sec, f/frag] (default: fragments): "
            )
        except EOFError:
            choice = ""
        normalized = _parse_strategy_choice(choice, strategy_outputs)
        if normalized is not None:
            return normalized
        print("Invalid choice. Please enter 1, 2, s/sec, f/frag, or the full strategy name.")


def _run_strategy_analysis(
    strategy: str,
    transcription,
    config: AppConfig,
    prompt_prefix: str,
    client: OllamaClient,
    args: argparse.Namespace,
) -> dict[str, object]:
    strategy_label = _strategy_display_name(strategy)
    chunks = build_chunks(
        transcription.segments,
        mode="segments" if strategy == "fragments" else "seconds",
        seconds_per_chunk=config.chunking.seconds_per_chunk,
        segments_per_chunk=config.chunking.segments_per_chunk,
    )
    if not chunks:
        raise RuntimeError(f"Strategy '{strategy_label}' produced no chunks to analyze")

    def on_model_debug(event: dict[str, object]) -> None:
        LOGGER.info(FINAL_OUTPUT_SEPARATOR)
        LOGGER.info(
            "Model debug | strategy=%s | phase=%s | chunk=%s | model=%s",
            strategy_label,
            event["phase"],
            event["chunk_index"],
            event["model_name"],
        )
        LOGGER.info("Command: %s", event["command"])
        LOGGER.info("Prompt:\n%s", event["prompt"])
        LOGGER.info("Model stdout:\n%s", (event["stdout"] or "").strip() or "(empty)")
        stderr_text = (event["stderr"] or "").strip()
        if stderr_text:
            LOGGER.info("Model stderr:\n%s", stderr_text)
        LOGGER.info(FINAL_OUTPUT_SEPARATOR)

    def on_topic_progress(completed: int, total: int, result) -> None:
        LOGGER.info(
            "Topic analysis [%s] %s | chunk=%s/%s | topic=%s | decision=%s",
            strategy_label,
            _format_progress_bar(completed, total),
            completed,
            total,
            result.active_topic,
            result.similarity_decision,
        )
        if result.changed_from_previous:
            LOGGER.info(
                "Provisional timecode [%s] %s -> %s",
                strategy_label,
                _seconds_to_hhmmss(result.start),
                result.active_topic,
            )

    topic_results = analyze_topics(
        chunks,
        transcription.detected_language,
        config,
        prompt_prefix,
        client,
        progress_callback=on_topic_progress,
        debug_callback=on_model_debug if args.verbose_debug else None,
    )
    timeline = build_timeline(topic_results)
    return {
        "strategy": strategy_label,
        "chunks": chunks,
        "topic_results": topic_results,
        "timeline": timeline,
        "timeline_text": render_timecodes(timeline),
    }


def _write_artifacts(
    run_directory: Path,
    config: AppConfig,
    transcription,
    strategy_outputs: dict[str, dict[str, object]],
    selected_strategy: str,
    keep_debug_artifacts: bool,
) -> dict[str, Path]:
    artifact_paths: dict[str, Path] = {}
    strategy_artifacts: dict[str, dict[str, Path]] = {}
    for strategy_name, payload in strategy_outputs.items():
        strategy_artifacts[strategy_name] = _write_strategy_artifacts(
            run_directory,
            strategy_name,
            payload["chunks"],
            payload["topic_results"],
            payload["timeline"],
            keep_intermediate_json=keep_debug_artifacts,
        )

    for strategy_name, files in strategy_artifacts.items():
        artifact_paths[f"{strategy_name}_timeline_text"] = files["timeline_text"]
    artifact_paths["selected_timeline_text"] = strategy_artifacts[selected_strategy]["timeline_text"]

    metadata = {
        "selected_strategy": selected_strategy,
        "available_strategies": list(strategy_outputs.keys()),
        "selected_output": strategy_artifacts[selected_strategy]["timeline_text"].name,
        "outputs": {
            strategy_name: files["timeline_text"].name
            for strategy_name, files in strategy_artifacts.items()
        },
    }
    artifact_paths["metadata_json"] = write_json(run_directory / "metadata.json", metadata)

    if keep_debug_artifacts:
        artifact_paths.update(
            _promote_strategy_outputs(strategy_artifacts[selected_strategy], run_directory, "canonical", selected_strategy)
        )

        other_strategies = [name for name in strategy_outputs if name != selected_strategy]
        if other_strategies:
            other_strategy = other_strategies[0]
            artifact_paths.update(
                {
                    f"other_{key}": path
                    for key, path in _promote_strategy_outputs(
                        strategy_artifacts[other_strategy],
                        run_directory,
                        "other",
                        other_strategy,
                    ).items()
                }
            )

        metadata.update(
            {
                "canonical_strategy": selected_strategy,
                "other_strategy": other_strategies[0] if other_strategies else None,
            }
        )
        artifact_paths["metadata_json"] = write_json(run_directory / "metadata.json", metadata)
        artifact_paths["transcript_json"] = write_json(run_directory / "transcript.json", serialize_transcription(transcription))
        artifact_paths["transcript_text"] = write_text(run_directory / "transcript.txt", render_transcript_text(transcription.segments))

    return artifact_paths


def run_pipeline(args: argparse.Namespace) -> dict[str, Path]:
    """Execute the full MP4 to timecodes pipeline and return artifact paths."""

    video_path = Path(args.video)
    config = _apply_overrides(load_config(args.config), args)
    keep_debug_artifacts = _should_keep_debug_artifacts(args, config)
    prereq_report = run_prereq_checks(video_path, config, args.ffmpeg_path)
    _log_stage(1, 6, "Preflight checks", "verifying video, packages, executables, GPU, and models")
    for line in format_prereq_report(prereq_report).splitlines():
        LOGGER.info(line)
    if args.prereq_only:
        return {}
    if not prereq_report.ok:
        raise RuntimeError("Prerequisite check failed. Fix the reported items before running the pipeline.")

    prompt_prefix = _load_prompt_prefix(args)
    run_directory = _build_run_directory(video_path, config.output.output_dir)
    temp_audio_path = run_directory / f"{video_path.stem}.wav"
    total_stages = 6

    _log_stage(2, total_stages, "Extract audio", str(video_path))
    extract_audio(video_path, temp_audio_path, ffmpeg_executable=args.ffmpeg_path)

    device_label = "GPU" if config.whisper.device.lower() != "cpu" else "CPU"
    _log_stage(3, total_stages, "Transcribe audio", f"Whisper={config.whisper.model} | device={device_label} ({config.whisper.device})")

    def on_transcription_progress(progress: float, detail: str) -> None:
        percent = int(max(0.0, min(progress, 1.0)) * 100)
        current = max(0, min(percent, 100))
        LOGGER.info("Transcription %s | %s", _format_progress_bar(current, 100), detail)

    transcription = transcribe_audio(
        str(temp_audio_path),
        config.whisper,
        language_override=args.language,
        progress_callback=on_transcription_progress,
    )
    LOGGER.info(
        "Transcription complete | detected_language=%s | audio_duration=%s",
        transcription.detected_language or "unknown",
        f"{transcription.audio_duration:.2f}s" if transcription.audio_duration is not None else "unknown",
    )

    selected_model = config.model_for_language(transcription.detected_language)
    strategy_names = [config.chunking.strategy] if config.chunking.strategy != "both" else ["seconds", "fragments"]
    strategy_detail = ", ".join(strategy_names)
    _log_stage(4, total_stages, "Build chunk strategies", f"strategies={strategy_detail}")
    _log_stage(5, total_stages, "Analyze topics", f"Ollama model={selected_model} | timeout={config.ollama.timeout_seconds}s")

    strategy_outputs: dict[str, dict[str, object]] = {}

    def run_with_client(strategy_name: str) -> tuple[str, dict[str, object]]:
        client = OllamaClient(config.ollama.executable, config.ollama.timeout_seconds)
        return strategy_name, _run_strategy_analysis(strategy_name, transcription, config, prompt_prefix, client, args)

    if len(strategy_names) == 1:
        strategy_name, payload = run_with_client(strategy_names[0])
        strategy_outputs[strategy_name] = payload
        LOGGER.info("Strategy [%s] complete | timeline_entries=%s", strategy_name, len(payload["timeline"]))
    else:
        LOGGER.info("Running seconds and fragments strategies in parallel")
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(run_with_client, strategy_name) for strategy_name in strategy_names]
            for future in futures:
                strategy_name, payload = future.result()
                strategy_outputs[strategy_name] = payload
                LOGGER.info("Strategy [%s] complete | timeline_entries=%s", strategy_name, len(payload["timeline"]))

    selected_strategy = _select_strategy(strategy_outputs, strategy_names[0] if len(strategy_names) == 1 else None)

    _log_stage(6, total_stages, "Write outputs", f"directory={run_directory} | selected_strategy={selected_strategy}")
    artifact_paths = _write_artifacts(
        run_directory,
        config,
        transcription,
        strategy_outputs,
        selected_strategy,
        keep_debug_artifacts,
    )
    LOGGER.info("Final timeline entries=%s", len(strategy_outputs[selected_strategy]["timeline"]))

    if not config.output.keep_temp_audio and temp_audio_path.exists():
        temp_audio_path.unlink()

    return artifact_paths


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments, run the pipeline, and print artifact locations."""

    parser = _build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(level=getattr(logging, args.log_level), format="[%(levelname)s] %(message)s")

    artifact_paths = run_pipeline(args)
    if args.prereq_only:
        return 0
    for name, path in artifact_paths.items():
        LOGGER.info("%s: %s", name, path)
    if args.output:
        timeline_text = artifact_paths["selected_timeline_text"].read_text(encoding="utf-8").strip()
        print(FINAL_OUTPUT_SEPARATOR)
        print("Final timecodes")
        print(FINAL_OUTPUT_SEPARATOR)
        if timeline_text:
            print(timeline_text)
    return 0