"""Local Ollama client with the stdin fallbacks proven in the legacy scripts."""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class OllamaResponse:
    """The raw response returned by a local Ollama invocation."""

    text: str
    stderr: str
    return_code: int
    command: str


class OllamaClient:
    """A small wrapper around `ollama run` for prompt-based local calls."""

    def __init__(self, executable: str, timeout_seconds: int) -> None:
        self.executable = executable
        self.timeout_seconds = timeout_seconds

    def generate(self, model_name: str, prompt: str) -> OllamaResponse:
        """Run a prompt against a local Ollama model and return raw output."""

        attempts = [
            [self.executable, "run", model_name],
            [self.executable, "run", model_name, "--prompt", "-"],
        ]

        for command in attempts:
            try:
                completed = subprocess.run(
                    command,
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired as error:
                raise RuntimeError(
                    f"Ollama model '{model_name}' timed out after {self.timeout_seconds} seconds"
                ) from error
            if completed.returncode == 0 and completed.stdout.strip():
                return OllamaResponse(
                    text=completed.stdout,
                    stderr=completed.stderr,
                    return_code=completed.returncode,
                    command=" ".join(command),
                )

        with tempfile.NamedTemporaryFile(delete=False, mode="w", encoding="utf-8", suffix=".txt") as handle:
            handle.write(prompt)
            temp_path = Path(handle.name)

        try:
            command = f'TYPE "{temp_path}" | "{self.executable}" run "{model_name}" --prompt -'
            try:
                completed = subprocess.run(
                    command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired as error:
                raise RuntimeError(
                    f"Ollama model '{model_name}' timed out after {self.timeout_seconds} seconds"
                ) from error
        finally:
            temp_path.unlink(missing_ok=True)

        return OllamaResponse(
            text=completed.stdout,
            stderr=completed.stderr,
            return_code=completed.returncode,
            command=command,
        )