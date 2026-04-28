"""Root entrypoint for the video topic timecode pipeline."""

from __future__ import annotations

from video_timecodes.pipeline import main


if __name__ == "__main__":
	raise SystemExit(main())
