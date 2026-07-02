---
name: video-review
description: Critiques a local YouTube video file's editing quality -- cut pacing/tempo (カット割り・テンポ), telop/subtitles (テロップ・字幕), and BGM/SE volume balance (音量バランス) -- and produces a Markdown report with per-category scores plus a chronological, timestamped list of specific issues and praise. Use this skill whenever the user gives a local video file path and asks for feedback, critique, review, or "添削" on the edit, wants to know if pacing/cuts/telop/audio levels are good, or mentions checking a video before uploading to YouTube. Trigger even without the word "review" -- phrases like "この動画どう思う", "編集チェックして", "音量おかしくない?", "テンポ悪くない?", "アップロード前に見てほしい" all call for this skill. Only applies to already-edited video files (mp4/mov/etc.), not raw footage, project files, or scripts/構成案.
---

# Video Review (YouTube動画編集添削)

## What this skill does, and why the pipeline is split this way

Some things about an edit are objectively measurable: exactly where a hard
cut lands, whether a stretch of audio is louder or quieter than its
surroundings, where the silence gaps are. Other things require actually
looking at the video: whether a telop is readable in the time it's on
screen, whether a cut *feels* jarring, whether pacing drags. ffmpeg is good
at the first kind and useless at the second.

So the flow is: run `scripts/analyze_video.py` to get the objective,
timestamped data, then look at the sampled frames it extracts to do the
judgment calls yourself, then write a single report that combines both.
Don't try to make the numbers say something they can't (e.g. the loudness
data tells you a segment is louder than its neighbors, not whether that's
because BGM is drowning out dialogue or because it's a big musical sting
that's supposed to be loud -- look at the frame to tell the difference).

## Step 1: Run the analysis script

```
python3 ~/.claude/skills/video-review/scripts/analyze_video.py "<video path>" --outdir <a scratch dir for extracted frames>
```

Requires `ffmpeg`/`ffprobe` on PATH -- if missing, tell the user to run
`brew install ffmpeg` (macOS) and stop there.

Useful flags:
- `--max-frames N` (default 25): cap on extracted frames. Raise a bit for
  very long videos (30+ min) so coverage doesn't get too sparse, but don't
  push this much past ~40 -- that's a lot of images to review per report.
- `--scene-threshold X` (default 0.4, range 0-1): scene-change sensitivity.
  If `cut_count` in the output looks way too low (missed obvious cuts) or
  way too high (flagging noise/motion as cuts), re-run with a lower or
  higher threshold respectively and use the better result.

The script prints one JSON object to stdout:

```
{
  "metadata": {duration_sec, width, height, fps, codec},
  "cut_timestamps": [5.0, 10.0, ...],      // seconds, where hard cuts were detected
  "cut_count": N,
  "silence_gaps": [{start, end, duration}, ...],
  "loudness_anomalies": [{start, end, direction: "loud"|"quiet", delta_lu}, ...],
  "sampled_frames": [{t, path}, ...],      // frame images, in chronological order
  "frame_dir": "..."
}
```

`loudness_anomalies` flags stretches whose momentary loudness deviates
sharply (default: 6 LU) from the local median around them. This is a
volume-*unevenness* detector, not dialogue-vs-BGM separation -- it can't
tell you "the music is louder than the voice," only "this bit is louder or
quieter than what surrounds it." Treat every entry as a candidate to check
against the frame at that timestamp, not a confirmed problem.

## Step 2: Look at the sampled frames

Read every file listed in `sampled_frames`, in timestamp order, with the
Read tool. This is the actual review work:

- **Telop/字幕**: Is there on-screen text? Is it readable (font size,
  contrast, not clipped by frame edges)? Cross-reference frame timestamps
  near each other to sense whether telops seem to stay up long enough to
  read, or change too fast.
- **カット割り・テンポ**: Look at consecutive sampled frames around each
  cut in `cut_timestamps`. Big unexplained jumps in composition/subject can
  mean a jarring cut; long gaps between cuts (check the spacing in
  `cut_timestamps` against `duration_sec`) can mean a stretch that drags.
- **音量バランス**: For each entry in `loudness_anomalies`, look at the
  frame nearest that timestamp for context (is it a musical sting, a scene
  transition, dialogue, silence for effect?) before deciding whether it's
  actually worth flagging to the user.
- General visual quality: framing, whether the same shot is held too long,
  anything else that would read as an editing miss to a viewer.

## Step 3: Write the report

Always use this exact structure:

```markdown
# 動画添削レポート: <ファイル名>

## スコアサマリ
| カテゴリ | スコア | 一言 |
|---|---|---|
| カット割り・テンポ | XX/100 | <one-line rationale> |
| テロップ・字幕 | XX/100 | <one-line rationale> |
| 音量バランス | XX/100 | <one-line rationale> |
| **総合** | **XX/100** | <one-line rationale> |

## タイムスタンプ別の指摘
- **mm:ss** [カテゴリタグ] <具体的な指摘。良かった点も遠慮なく含める>
- **mm:ss** [カテゴリタグ] ...
  (chronological order, covering every real finding from step 2 -- not
  padded with filler, not skipping real issues to keep the list short)
```

Category tags for the timestamped list: `テンポ`, `テロップ`, `音量`,
`その他`. Scores should actually vary based on what was found -- don't
default to a narrow "70-85 for everything" band; a video with no real
issues in a category can score 90+, one with a real recurring problem
should drop meaningfully below 60.

## Known limitations to mention if relevant

- Volume analysis can't separate voice from music/SE (see above) -- if the
  user needs that precision, say so rather than guessing.
- Scene detection catches hard cuts well; slow dissolves/crossfades and
  very subtle cuts may be missed or under-counted.
- Frame sampling is capped, so very short (sub-second) visual glitches
  between sampled frames can be missed. If the user flags something at a
  specific timestamp that wasn't caught, extract a frame there directly
  (`ffmpeg -ss <t> -i <video> -frames:v 1 -update 1 -q:v 2 <out>.jpg`) and look at it.
