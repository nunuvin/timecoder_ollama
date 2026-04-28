"""Preflight prerequisite checks for the video topic timecode pipeline."""

from __future__ import annotations

import shutil
import subprocess
import warnings
from dataclasses import dataclass
from pathlib import Path

from .config_loader import AppConfig


@dataclass(slots=True)
class PrereqCheck:
    """One prerequisite check row in the preflight report."""

    name: str
    ok: bool
    detail: str


@dataclass(slots=True)
class PrereqReport:
    """Aggregated preflight report with pass/fail state."""

    checks: list[PrereqCheck]

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)


def _run_command(command: list[str]) -> tuple[bool, str]:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
    except Exception as error:
        return False, str(error)

    output = (completed.stdout or completed.stderr or "").strip()
    if completed.returncode != 0:
        return False, output or f"exit code {completed.returncode}"
    return True, output


def _check_video_path(video_path: Path) -> PrereqCheck:
    if video_path.exists() and video_path.is_file():
        return PrereqCheck("input video", True, str(video_path))
    return PrereqCheck("input video", False, f"missing file: {video_path}")


def _check_python_package(module_name: str) -> PrereqCheck:
    warnings.filterwarnings(
        "ignore",
        message="pkg_resources is deprecated as an API.*",
        category=UserWarning,
    )
    try:
        __import__(module_name)
    except Exception as error:
        return PrereqCheck(f"python package '{module_name}'", False, str(error))
    return PrereqCheck(f"python package '{module_name}'", True, "import succeeded")


def _check_executable(name: str, command: list[str]) -> PrereqCheck:
    resolved = shutil.which(command[0]) if len(command) == 1 or command[0] == name else None
    ok, detail = _run_command(command)
    if resolved:
        detail = f"{resolved} | {detail}" if detail else resolved
    return PrereqCheck(f"executable '{name}'", ok, detail)


def _check_ollama_models(executable: str, required_models: list[str]) -> list[PrereqCheck]:
    ok, detail = _run_command([executable, "list"])
    if not ok:
        return [PrereqCheck("ollama models", False, detail)]

    listed_models: set[str] = set()
    for line in detail.splitlines():
        stripped = line.strip()
        if not stripped or stripped.upper().startswith("NAME"):
            continue
        listed_models.add(stripped.split()[0])

    checks: list[PrereqCheck] = []
    for model_name in required_models:
        checks.append(
            PrereqCheck(
                f"ollama model '{model_name}'",
                model_name in listed_models,
                "installed" if model_name in listed_models else "missing from 'ollama list'",
            )
        )
    return checks


def _check_gpu_support(config: AppConfig) -> PrereqCheck:
    if config.whisper.device.lower() == "cpu":
        return PrereqCheck("whisper device", True, "CPU requested")

    try:
        import ctranslate2
    except Exception as error:
        return PrereqCheck("whisper GPU runtime", False, f"failed to import ctranslate2: {error}")

    try:
        device_count = ctranslate2.get_cuda_device_count()
    except Exception as error:
        return PrereqCheck("whisper GPU runtime", False, f"failed to query CUDA devices: {error}")

    if device_count > 0:
        return PrereqCheck("whisper GPU runtime", True, f"CUDA devices available: {device_count}")
    return PrereqCheck("whisper GPU runtime", False, "no CUDA devices reported by ctranslate2")


def run_prereq_checks(video_path: Path, config: AppConfig, ffmpeg_executable: str) -> PrereqReport:
    """Run all preflight prerequisite checks and return a printable report."""

    checks = [
        _check_video_path(video_path),
        _check_python_package("faster_whisper"),
        _check_executable("ffmpeg", [ffmpeg_executable, "-version"]),
        _check_executable("ollama", [config.ollama.executable, "--version"]),
        _check_gpu_support(config),
    ]
    required_models = sorted(
        {
            config.ollama.english_model,
            config.ollama.russian_model,
            config.ollama.fallback_model,
        }
    )
    checks.extend(_check_ollama_models(config.ollama.executable, required_models))
    return PrereqReport(checks)


def format_prereq_report(report: PrereqReport) -> str:
    """Render the preflight report as readable text."""

    lines = ["Prerequisite report"]
    for check in report.checks:
        status = "OK" if check.ok else "FAIL"
        lines.append(f"- [{status}] {check.name}: {check.detail}")
    lines.append(f"Overall: {'OK' if report.ok else 'FAIL'}")
    return "\n".join(lines)