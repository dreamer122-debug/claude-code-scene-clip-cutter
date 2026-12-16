#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cut ONE long video into non-overlapping clips, one after another, (default 10-30 s) along scene changes.

Pipeline:
  1. analyze   blur, motion and scene-change score per frame (small copy, fast)
  2. plan      shots = stretches between scene cuts; drop seconds that are
               unusually blurry/shaky; split each shot into min..max second clips
  3. export    re-encode each clip, frame accurate, source resolution and audio kept

Usage:
  python cut_scenes.py <video> [out_dir] [options]

Run with -h for all options. The source file is never modified.
"""
import argparse
import math
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import broll_common as bc  # noqa: E402


def plan(video, frames, scores, total, o):
    if o.soft_thr > 0:
        cuts, soft = bc.scene_cuts_quiet(video, frames, scores, o.cut_thr, soft_thr=o.soft_thr)
    else:
        cuts, soft = bc.scene_cuts(scores, o.cut_thr), 0
    sblur, smot, max_sec = bc.per_second(frames, total)
    bad, blur_thr, mot_thr, med_blur = bc.bad_seconds(
        sblur, smot, max_sec, blur_floor=o.blur_floor, mot_floor=o.mot_floor)
    if o.no_quality:
        bad = set()

    def subtract_bad(a, b):
        segs, cur = [], a
        s = int(math.floor(a))
        while s < b:
            if s in bad:
                if cur < s:
                    segs.append((cur, float(s)))
                cur = float(s + 1)
            s += 1
        if cur < b:
            segs.append((cur, b))
        return [(x, min(y, b)) for (x, y) in segs if y > x]

    def split_seg(a, b):
        length = b - a
        if length < o.min:
            return []
        if length <= o.max:
            return [(a, b)]
        n = round(length / o.target)
        n = max(math.ceil(length / o.max), min(n, math.floor(length / o.min)))
        p = length / n
        return [(a + i * p, a + (i + 1) * p) for i in range(n)]

    bounds = [0.0] + cuts + [total]
    clips = []
    for i in range(len(bounds) - 1):
        a = bounds[i] + (o.guard_after if i > 0 else 0.0)
        b = bounds[i + 1] - (o.guard_before if i < len(bounds) - 2 else 0.0)
        b = min(b, total)
        if b - a < o.min:
            continue
        for (sa, sb) in subtract_bad(a, b):
            clips.extend(split_seg(sa, sb))
    clips.sort()

    lens = [b - a for a, b in clips]
    kept = sum(lens)
    print("# Frames analyzed : %d | seconds: %d" % (len(frames), max_sec + 1))
    if o.soft_thr > 0:
        print("# Scene cuts      : %d (score >= %g: %d; quiet cuts, score %g-%g alone in a calm second: %d)"
              % (len(cuts), o.cut_thr, len(cuts) - soft, o.soft_thr, o.cut_thr, soft))
    else:
        print("# Scene cuts      : %d (scene score >= %g)" % (len(cuts), o.cut_thr))
    print("# Quality filter  : %s  BLUR_LIMIT=%.2f (median blur %.2f)  SHAKE_LIMIT=%.2f" % (
        "OFF" if o.no_quality else "ON", blur_thr, med_blur, mot_thr))
    print("# Seconds dropped (blurry/shaky): %d" % len(bad))
    print("# Clips %g-%gs      : %d" % (o.min, o.max, len(clips)))
    if lens:
        print("# Kept: %.0fs / %.0fs (%.0f%%) | length min=%.1f max=%.1f mean=%.1fs" % (
            kept, total, 100 * kept / total, min(lens), max(lens), kept / len(lens)))
    shots = [b - a for a, b in zip(bounds, bounds[1:])]
    longest = max(shots) if shots else 0.0
    mid = sorted(shots)[len(shots) // 2] if shots else 0.0
    short = sum(x for x in shots if x < o.min + o.guard_after + o.guard_before)
    hint = "--min %g --max %g --target %g" % (
        max(1.0, math.floor(mid - 0.5)),
        max(math.ceil(mid) + 2, min(o.max, math.ceil(longest) + 2)), max(2.0, round(mid)))
    if not clips:
        print("# ! 0 clips: the shots are shorter than --min %g (typical shot %.1fs, longest %.1fs)."
              % (o.min, mid, longest))
        print("#   Set --min below the typical shot length, e.g. " + hint)
    elif kept < 0.5 * total:
        print("# ! Only %.0f%% of the source is kept. Typical shot %.1fs, longest %.1fs; "
              "%.0fs sits in shots shorter than --min %g, %d s dropped as blurry/shaky."
              % (100 * kept / total, mid, longest, short, o.min, len(bad)))
        if mid < o.min:
            print("#   To keep more, set --min below the typical shot length, e.g. " + hint)
        elif len(bad) > short:
            print("#   To keep more, raise --mot-floor / --blur-floor or use --no-quality.")
    return clips


def export(video, clips, outdir, o, info):
    os.makedirs(outdir, exist_ok=True)
    enc = bc.encoder_args(o.vcodec, info["height"] or 1080, o.crf)
    audio = ["-an"] if (o.mute or not info["has_audio"]) else ["-c:a", "aac", "-b:a", "192k"]
    stem = bc.safe_stem(video)
    old = [f for f in os.listdir(outdir) if f.startswith(stem + "_clip_") and f.lower().endswith(".mp4")]
    if old:
        print("  ! %d older clip(s) of '%s' are already in this folder; files with the same name are replaced." % (len(old), stem))
    rows = []
    n = len(clips)
    for i, (a, b) in enumerate(clips, 1):
        dur = b - a
        name = "%s_clip_%03d_%s-%s.mp4" % (stem, i, bc.mmss(a), bc.mmss(b))
        dst = os.path.join(outdir, name)
        cmd = bc.ffmpeg_base() + ["-y"] + bc.thread_args() + [
            "-ss", "%.3f" % a, "-t", "%.3f" % dur, "-i", video] + enc + audio + \
            bc.thread_args() + ["-movflags", "+faststart", dst]
        r = bc.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print("  ! export failed for %s: %s" % (name, r.stderr.strip()[-300:]))
            continue
        rows.append((i, name, a, b, dur))
        print("[%3d/%3d] %s (%.1fs)" % (i, n, name, dur))
    others = bc.merge_index(
        os.path.join(outdir, "00_clip_index.tsv"),
        ["source", "no", "file", "start_s", "end_s", "length_s"],
        stem,
        [[stem, i, name, "%.3f" % a, "%.3f" % b, "%.3f" % d] for (i, name, a, b, d) in rows])
    if others:
        print("  (index keeps %d row(s) of other source files already in this folder)" % others)
    return len(rows)


def main():
    ap = argparse.ArgumentParser(
        description="Cut one long video into 10-30 s clips along scene changes.")
    ap.add_argument("video")
    ap.add_argument("out_dir", nargs="?", help="default: <video name>_clips next to the source")
    ap.add_argument("--min", type=float, default=10.0, help="shortest clip in seconds (default 10)")
    ap.add_argument("--max", type=float, default=30.0, help="longest clip in seconds (default 30)")
    ap.add_argument("--target", type=float, default=18.0, help="preferred clip length (default 18)")
    ap.add_argument("--cut-thr", type=float, default=9.0, help="scene-change threshold; lower = more cuts (default 9)")
    ap.add_argument("--soft-thr", type=float, default=4.0, help="also cut at a weaker score (this value up to --cut-thr) when it is one isolated jump in a calm second, e.g. a hard cut between two dark shots; 0 = off (default 4)")
    ap.add_argument("--no-quality", action="store_true", help="only cut along scenes, drop nothing")
    ap.add_argument("--mot-floor", type=float, default=25.0, help="shake ceiling; lower (10-12) = stricter (default 25)")
    ap.add_argument("--blur-floor", type=float, default=8.0, help="blur ceiling; lower = stricter (default 8)")
    ap.add_argument("--guard-after", type=float, default=0.30, help="seconds skipped right after a scene cut")
    ap.add_argument("--guard-before", type=float, default=0.12, help="seconds skipped right before a scene cut")
    ap.add_argument("--mute", action="store_true", help="drop the audio track")
    ap.add_argument("--vcodec", default="libx264", help="libx264 (default), libx265, or a hardware encoder such as h264_videotoolbox / h264_nvenc")
    ap.add_argument("--crf", type=int, default=18, help="quality for libx264/libx265 (default 18)")
    ap.add_argument("--plan-only", action="store_true", help="print the plan and the clip list, export nothing (cutlist.tsv is kept when --work is set)")
    ap.add_argument("--work", help="folder for intermediate files (default: a temp folder)")
    o = ap.parse_args()

    if not os.path.isfile(o.video):
        bc.die("file not found: " + o.video)
    if o.min <= 0 or o.max < o.min or o.target <= 0:
        bc.die("--min and --target must be positive and --min not larger than --max")
    video = os.path.abspath(o.video)
    base = os.path.splitext(os.path.basename(video))[0]
    outdir = os.path.abspath(o.out_dir) if o.out_dir else os.path.join(
        os.path.dirname(video), base + "_clips")
    work = os.path.abspath(o.work) if o.work else tempfile.mkdtemp(prefix="scenecut_")
    os.makedirs(work, exist_ok=True)
    try:
        process(video, outdir, work, o)
    finally:
        if not o.work:
            shutil.rmtree(work, ignore_errors=True)   # leave no temp folder behind


def process(video, outdir, work, o):
    info = bc.probe(video)
    if not info["ok"] or info["duration"] <= 0:
        bc.die("cannot read video: " + video)
    total = info["duration"]
    print("== SOURCE: %s (%.1fs, %dx%d) -> %s ==" % (
        video, total, info["width"], info["height"], outdir))

    print("== [1/3] Analyze blur / motion / scene changes ==")
    metrics = os.path.join(work, "metrics.txt")
    n = bc.analyze(video, metrics)
    print("   %d frames measured" % n)
    frames, scores = bc.parse_metrics(metrics)
    if not frames:
        bc.die("the analysis produced no frames")

    print("== [2/3] Plan ==")
    clips = plan(video, frames, scores, total, o)
    for i, (a, b) in enumerate(clips, 1):
        print("   %3d  %8.2f - %8.2f s  (%.1fs)" % (i, a, b, b - a))
    if o.work:
        cutlist = os.path.join(work, "cutlist.tsv")
        with open(cutlist, "w", encoding="utf-8") as f:
            for i, (a, b) in enumerate(clips, 1):
                f.write("%d\t%.3f\t%.3f\t%.3f\n" % (i, a, b, b - a))
        print("   cutlist: " + cutlist)
    if o.plan_only:
        print("== PLAN ONLY: nothing exported ==")
        return
    if not clips:
        print("== DONE: 0 clips ==")
        return

    print("== [3/3] Export (source resolution kept) ==")
    done = export(video, clips, outdir, o, info)
    print("== DONE: %d clips -> %s (index: 00_clip_index.tsv) ==" % (done, outdir))


if __name__ == "__main__":
    main()
