#!/usr/bin/env python3
"""
Analyze a local video file with ffmpeg for YouTube-editing critique purposes.

Produces one JSON blob (on stdout) containing:
  - basic metadata (duration, resolution, fps, codec)
  - detected hard-cut timestamps (scene changes)
  - silence gaps
  - loudness anomalies (segments whose volume deviates sharply from their
    local surroundings -- a volume-*unevenness* detector, not true
    dialogue/BGM source separation)
  - a capped set of sampled frame images (at cuts + evenly spaced fill
    points) extracted to a frame directory, for a human/vision-model to
    review the visual/telop side of things

This script only does the parts ffmpeg can measure objectively. Anything
about how the cuts *feel*, whether telops are readable, whether the BGM
truly clashes with dialogue, etc. is intentionally left to whoever reads
the sampled frames + this JSON afterwards.
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def probe_metadata(path):
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration:stream=width,height,r_frame_rate,codec_name,codec_type",
        "-of", "json", path,
    ]
    r = run(cmd)
    data = json.loads(r.stdout)
    duration = float(data["format"]["duration"])
    video_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    fps = None
    if video_stream.get("r_frame_rate"):
        num, den = video_stream["r_frame_rate"].split("/")
        den = float(den) if float(den) != 0 else 1
        fps = round(float(num) / den, 2)
    return {
        "duration_sec": round(duration, 2),
        "width": video_stream.get("width"),
        "height": video_stream.get("height"),
        "fps": fps,
        "codec": video_stream.get("codec_name"),
    }


def detect_scenes(path, threshold=0.4):
    """Hard-cut timestamps via ffmpeg's scene-change score."""
    cmd = ["ffmpeg", "-i", path, "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"]
    r = run(cmd)
    times = []
    for line in r.stderr.splitlines():
        if "showinfo" not in line:
            continue
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            times.append(round(float(m.group(1)), 2))
    return times


def detect_silence(path, noise_db=-35, min_dur=0.7):
    cmd = ["ffmpeg", "-i", path, "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"]
    r = run(cmd)
    silences = []
    start = None
    for line in r.stderr.splitlines():
        m1 = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        m2 = re.search(r"silence_end:\s*(-?[\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", line)
        if m1:
            start = float(m1.group(1))
        if m2 and start is not None:
            end = float(m2.group(1))
            dur = float(m2.group(2))
            silences.append({"start": round(max(start, 0), 2), "end": round(end, 2), "duration": round(dur, 2)})
            start = None
    return silences


def analyze_loudness(path):
    """Per-~100ms momentary loudness (LUFS) series via ffmpeg's ebur128 filter."""
    cmd = ["ffmpeg", "-i", path, "-filter_complex", "ebur128=peak=true", "-f", "null", "-"]
    r = run(cmd)
    series = []
    for line in r.stderr.splitlines():
        if "Parsed_ebur128" not in line:
            continue
        m = re.search(r"t:\s*([\d.]+)\s+TARGET:.*?M:\s*(-?[\d.]+|-inf|-?nan)", line)
        if not m:
            continue
        t = float(m.group(1))
        raw = m.group(2)
        m_loud = None if raw in ("-inf", "-nan", "nan") else float(raw)
        series.append({"t": round(t, 2), "M": m_loud})
    return series


def find_loudness_anomalies(series, window_sec=10, deviation_lu=6):
    """Flag stretches whose momentary loudness deviates sharply from the local median.

    This is a volume-*unevenness* detector (compares each moment to its own
    neighbourhood), not a dialogue-vs-BGM comparison -- doing that properly
    would need source separation, which is out of scope here.
    """
    # Skip the first ~0.4s: ebur128 needs a short warm-up window before its
    # momentary loudness reading is meaningful, so early samples are noise,
    # not a real "video starts too quiet" issue.
    vals = [(p["t"], p["M"]) for p in series if p["M"] is not None and p["t"] >= 0.4]
    if len(vals) < 5:
        return []
    times = [v[0] for v in vals]
    levels = [v[1] for v in vals]
    n = len(vals)
    flagged = [False] * n
    for i in range(n):
        t0 = times[i]
        window_vals = [levels[j] for j in range(n) if j != i and abs(times[j] - t0) <= window_sec]
        if len(window_vals) < 3:
            continue
        local_median = statistics.median(window_vals)
        if abs(levels[i] - local_median) >= deviation_lu:
            flagged[i] = True

    anomalies = []
    i = 0
    while i < n:
        if not flagged[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and flagged[j + 1] and (times[j + 1] - times[j]) < 2.0:
            j += 1
        seg_vals = levels[i:j + 1]
        local_median = statistics.median(
            [levels[k] for k in range(n) if abs(times[k] - times[i]) <= window_sec]
        )
        direction = "loud" if statistics.mean(seg_vals) > local_median else "quiet"
        anomalies.append({
            "start": round(times[i], 2),
            "end": round(times[j], 2),
            "direction": direction,
            "delta_lu": round(statistics.mean(seg_vals) - local_median, 1),
        })
        i = j + 1
    return anomalies


def pick_frame_timestamps(duration, cuts, max_frames=25):
    """Cut points, plus evenly-spaced fill points so no stretch of video goes unsampled."""
    candidates = sorted(set(t for t in cuts if 0 <= t <= duration))
    fill_interval = max(duration / max_frames, 8)

    filled = []
    prev = 0.0
    filled.append(0.0)
    for c in candidates:
        while c - prev > fill_interval:
            prev += fill_interval
            filled.append(round(prev, 2))
        filled.append(c)
        prev = c
    while duration - prev > fill_interval:
        prev += fill_interval
        filled.append(round(prev, 2))

    all_ts = sorted(set(t for t in filled if 0 <= t <= duration))
    if len(all_ts) > max_frames:
        step = len(all_ts) / max_frames
        all_ts = sorted(set(all_ts[int(i * step)] for i in range(max_frames)))
    return all_ts


def extract_frames(path, timestamps, outdir):
    os.makedirs(outdir, exist_ok=True)
    frames = []
    for t in timestamps:
        fname = f"frame_{t:07.2f}.jpg"
        fpath = os.path.join(outdir, fname)
        cmd = ["ffmpeg", "-y", "-ss", str(t), "-i", path, "-frames:v", "1", "-update", "1", "-q:v", "2", fpath]
        run(cmd)
        if os.path.exists(fpath):
            frames.append({"t": t, "path": fpath})
    return frames


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video", help="Path to the local video file to analyze")
    ap.add_argument("--outdir", default=None, help="Directory to save extracted frames (default: a new temp dir)")
    ap.add_argument("--max-frames", type=int, default=25, help="Cap on number of sampled frames extracted")
    ap.add_argument("--scene-threshold", type=float, default=0.4, help="ffmpeg scene-change sensitivity (0-1, lower = more cuts detected)")
    args = ap.parse_args()

    if not os.path.exists(args.video):
        print(json.dumps({"error": f"file not found: {args.video}"}))
        sys.exit(1)

    for tool in ("ffmpeg", "ffprobe"):
        if run(["which", tool]).returncode != 0:
            print(json.dumps({"error": f"{tool} not found on PATH. Install with: brew install ffmpeg"}))
            sys.exit(1)

    outdir = args.outdir or tempfile.mkdtemp(prefix="video_review_frames_")

    meta = probe_metadata(args.video)
    cuts = detect_scenes(args.video, args.scene_threshold)
    silences = detect_silence(args.video)
    loudness_series = analyze_loudness(args.video)
    anomalies = find_loudness_anomalies(loudness_series)
    frame_timestamps = pick_frame_timestamps(meta["duration_sec"], cuts, args.max_frames)
    frames = extract_frames(args.video, frame_timestamps, outdir)

    result = {
        "video": args.video,
        "metadata": meta,
        "cut_timestamps": cuts,
        "cut_count": len(cuts),
        "silence_gaps": silences,
        "loudness_anomalies": anomalies,
        "sampled_frames": frames,
        "frame_dir": outdir,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
