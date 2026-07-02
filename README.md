# video-review

A Claude Code skill that critiques a local YouTube video file's editing: cut
pacing/tempo (カット割り・テンポ), on-screen text/subtitles (テロップ・字幕),
and BGM/SE volume balance (音量バランス). Give it a video file path and it
returns a Markdown report with per-category scores and a chronological,
timestamped list of specific findings.

It works by running `ffmpeg`/`ffprobe` to objectively measure what can be
measured (hard cuts, silence gaps, loudness anomalies), then sampling frames
from the video for Claude to visually review the things ffmpeg can't judge
(telop readability, whether a cut feels jarring, whether pacing drags).

## Requirements

- [Claude Code](https://claude.com/claude-code)
- `ffmpeg` / `ffprobe` on your PATH (macOS: `brew install ffmpeg`)
- Python 3 (standard library only, no extra packages needed)

## Install

```
npx skills add saeko-0916/youtube-video-review
```

This installs the skill to your user-level Claude Code skills directory. In
any Claude Code session, give it a local video file path and ask for
feedback/critique/添削 -- the skill triggers automatically.

## What it can't do

- It can't separate dialogue from BGM/SE, so volume feedback is based on
  detecting stretches that are louder/quieter than their surroundings, not a
  true "is the music drowning out the voice" judgment.
- Scene detection catches hard cuts well; slow dissolves/crossfades and very
  subtle cuts may be under-counted.

See `skills/video-review/SKILL.md` for the full pipeline details.

## License

MIT -- see [LICENSE](LICENSE).
