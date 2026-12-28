#!/usr/bin/env python3
"""把 frames/*.jpg（2160x3840）+ music.wav 编成竖版 4K60 / 1080p60 MP4 + 封面。"""
import os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))          # 清影项目根（清影/）
sys.path.insert(0, os.path.join(ROOT, "app", ".venv", "lib", "python3.12", "site-packages"))
import imageio_ffmpeg  # noqa: E402

FF = imageio_ffmpeg.get_ffmpeg_exe()
OUT4K = os.path.join(ROOT, "release", "清影-产品片-v7-4K60.mp4")
OUT1080 = os.path.join(ROOT, "release", "清影-产品片-v7-1080p60.mp4")
COVER = os.path.join(ROOT, "release", "清影-产品片-v7-封面.png")
DUR = "42.9"

def encode(out, vf_extra, crf):
    cmd = [
        FF, "-y", "-hide_banner", "-loglevel", "error", "-nostats",
        "-framerate", "60", "-start_number", "0", "-i", os.path.join(HERE, "frames", "f%05d.jpg"),
        "-i", os.path.join(HERE, "audio", "mix.wav"),
        "-vf", "scale=in_range=full:out_range=limited,format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=limited" + vf_extra,
        "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-profile:v", "high", "-level", "5.2",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-pix_fmt", "yuv420p", "-r", "60",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
        "-t", DUR, "-movflags", "+faststart", out,
    ]
    t0 = time.time()
    print("encoding ->", out, flush=True)
    r = subprocess.run(cmd)
    print("ffmpeg exit", r.returncode, f"{time.time()-t0:.0f}s", flush=True)
    if r.returncode == 0:
        print("size MB", round(os.path.getsize(out)/1e6, 1), flush=True)

if __name__ == "__main__":
    encode(OUT4K, "", 16)
    encode(OUT1080, ",scale=1080:1920:flags=lanczos", 17)
    # 封面：取第 150 帧（t=2.5s 标题段落）
    subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-i", os.path.join(HERE, "frames", "f00150.jpg"),
                    "-vf", "scale=1080:1920:flags=lanczos", COVER])
    print("cover", round(os.path.getsize(COVER)/1e6, 2), "MB", flush=True)
