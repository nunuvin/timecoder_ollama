# Video Topic Timecodes

This project turns a local MP4 into topic-change timecodes using:

- `ffmpeg` for audio extraction
- `faster-whisper` for transcription
- local `ollama` models for short topic generation

The legacy scripts remain under `old/` as reference. The working pipeline now lives under `video_timecodes/` and is split by responsibility instead of keeping transcription and topic analysis in large single-purpose scripts.

## Layout

- `main.py` - root CLI entrypoint
- `config/default.jsonc` - commented config with examples and defaults
- `video_timecodes/audio_extractor.py` - MP4 to WAV extraction
- `video_timecodes/transcriber.py` - Whisper wrapper returning normalized transcript segments
- `video_timecodes/chunker.py` - seconds-based and segment-count chunking
- `video_timecodes/ollama_client.py` - local Ollama invocation with Windows fallback
- `video_timecodes/topic_analyzer.py` - per-chunk topic generation and change detection
- `video_timecodes/renderers.py` - JSON and text artifact output
- `video_timecodes/pipeline.py` - CLI orchestration

## Requirements

Install Python dependencies:

```powershell
pip install -r requirements.txt
```

Install or provide locally:

- `ffmpeg` on `PATH`, or pass `--ffmpeg-path`
- `ollama` on `PATH`
- local Ollama models already pulled:
  - `gemma2:latest`
  - `rscr/vikhr_llama3.1_8b:Q4_K_M`
or modify the config/default.jsonc

## Configuration

The config file format is JSON with support for:

- `# line comments`
- `/* block comments */`

Defaults live in `config/default.jsonc`. Copy it if you want a project-specific variant and pass it with `--config`.

Relevant settings:

- `whisper.language`: `null` means auto-detect
- `ollama.language_models`: map Whisper language codes like `en`, `ru`, `de`, `es`, `pt-br` to Ollama model names
- `ollama.fallback_model`: used when no language-code mapping matches
- `chunking.strategy`: `both`, `seconds`, or `fragments`
- `chunking.mode`: `seconds` or `segments`
- `prompts.system_prompt`: the base prompt for chunk topic generation
- `prompts.similarity_prompt`: the base prompt for same-topic vs changed-topic checks
- `prompts.title_word_limit`: topic title cap

Example language mapping:

```jsonc
"ollama": {
  "executable": "ollama",
  "timeout_seconds": 600,
  "language_models": {
    "en": "gemma2:latest",
    "ru": "rscr/vikhr_llama3.1_8b:Q4_K_M",
    "de": "some-german-model:latest",
    "es": "some-spanish-model:latest",
    "pt-br": "some-brazilian-portuguese-model:latest"
  },
  "fallback_model": "gemma2:latest"
}
```

## Usage

Basic run:

```powershell
python main.py path\to\video.mp4
```

Choose a different output destination directory:

```powershell
python main.py path\to\video.mp4 --output-destination outputs
python main.py path\to\video.mp4 --output-destination my_results
```

The final timecode list is printed to stdout by default at the end of the run in a separated block. Disable that with:

```powershell
python main.py path\to\video.mp4 --no-output
```

GPU is the default for Whisper. Force CPU if needed:

```powershell
python main.py path\to\video.mp4 --no-gpu
python main.py path\to\video.mp4 --gpu
```

Use a custom config and prompt prefix:

```powershell
python main.py path\to\video.mp4 --config config\default.jsonc --prompt-prefix "Keep topic titles under 5 words."
```

Show raw Ollama prompt and model output for each chunk call:

```powershell
python main.py path\to\video.mp4 --verbose-debug
```

Print the prerequisite report without running the pipeline:

```powershell
python main.py path\to\video.mp4 --prereq-only
```

Increase the Ollama timeout if a local model is slow:

```powershell
python main.py path\to\video.mp4 --ollama-timeout-seconds 900
```

Override chunking at runtime:

```powershell
python main.py path\to\video.mp4 --strategy fragments --chunk-segments 10
python main.py path\to\video.mp4 --strategy seconds --chunk-seconds 45
python main.py path\to\video.mp4 --strategy both
```

Force a language if auto-detection is wrong:

```powershell
python main.py path\to\video.mp4 --language ru
```

## Output files

Each run writes to `<output-destination>/<video-stem>/` by default, with `outputs` as the default destination directory.

Normal runs clear the existing run directory first and keep only the per-strategy timecode text files. Verbose or debug-like runs keep the richer artifacts for inspection.

Always written:

- `timecodes_seconds.txt` - seconds-based readable timecodes when that strategy runs
- `timecodes_fragments.txt` - fragments-based readable timecodes when that strategy runs
- `metadata.json` - selected strategy and the output file chosen for the final printed result

When `--verbose-debug`, `--log-level DEBUG`, or a config override enables extra retention, the run also keeps:

- `canonical_<strategy>_timecodes.txt` and `canonical_<strategy>_timecodes.json`
- `canonical_<strategy>_topic_changes.txt` and `canonical_<strategy>_topic_changes.json`
- `other_<strategy>_timecodes.txt` and `other_<strategy>_timecodes.json`
- `other_<strategy>_topic_changes.txt` and `other_<strategy>_topic_changes.json`
- `metadata.json`
- `timecodes_seconds.txt` and `timecodes_seconds.json`
- `timecodes_fragments.txt` and `timecodes_fragments.json`
- `topic_changes_seconds.txt` and `topic_changes_fragments.txt`
- `transcript.json` - detected language, duration, and transcript segments
- `transcript.txt` - readable transcript with timestamps
- `chunks.json` - exact chunk boundaries and texts fed into the LLM
- `chunk_topics.json` - per-chunk topic decisions and similarity checks

## Notes

- Time handling stays in Python. The LLM does not generate timecodes.
- Topic labels are normalized so noisy model output is reduced to a short title.
- When adjacent chunk topics differ, the pipeline asks Ollama for a strict `SAME` or `CHANGED` decision before starting a new range.
- The default chunking strategy is `both`: seconds-based and fragments-based analyses run in parallel, both outputs are shown, and the user selects which one becomes the final output.
- Invalid strategy input in the selection prompt is rejected and the prompt repeats until a valid choice is entered.
- Runtime logs now show stage progress, transcription progress, topic-analysis progress, the selected models, and provisional timecodes as topic changes are detected.
- `--verbose-debug` prints raw Ollama prompts, raw model stdout, and stderr for each topic and similarity call.
- Normal runs keep only `timecodes_seconds.txt` and `timecodes_fragments.txt` for the executed strategies. Debug-like runs also keep canonical/other, metadata, and intermediate files.
- Every run starts with a prerequisite report that checks the input file, `faster-whisper`, `ffmpeg`, `ollama`, configured Ollama models, and GPU readiness when GPU mode is requested.
- The `pkg_resources` deprecation warning coming from `ctranslate2` is filtered in the transcription path because it is emitted by the dependency, not by this project.
- Whisper transcription runs in an isolated worker process so a native teardown failure in the GPU runtime does not stop the main pipeline before chunking and final timecodes are produced.