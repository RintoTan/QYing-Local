#!/usr/bin/env python3
"""清影产品片 v6 混音：Lyria 空旷 ambient BGM（17.40s 起取 28.0s）
+ Freesound SFX 钉帧（前半段按 v1.7 真界面演示的新动作重排：解析 → 结果滚动 → 只要声音 → 封面多尺寸 → 深色模式）。

沿用 v5/v6 配方：BGM_GAIN 0.26、sfx ×1.25、按 SFX 能量 ducking、峰值 ≤0.94、RMS 约 -23.8 dB。
"""
import os
import subprocess
import sys
import wave

sys.path.insert(0, "/tmp/pynp")
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 48000
DUR = 42.9
N = int(SR * DUR)
import imageio_ffmpeg

FF = imageio_ffmpeg.get_ffmpeg_exe()
OFFSET = 2.00  # v7: 换成 bgm_alt（v4 曲目），2.0s 起取 42.9s，36.0s 高潮落在卖点墙 34.0s
SFX = os.path.join(HERE, "sfx")

BGM_GAIN = 0.22
DUCK_DEPTH = 0.36


def decode(path):
    raw = subprocess.run([FF, "-v", "error", "-i", path, "-ar", str(SR), "-ac", "2", "-f", "f32le", "pipe:1"],
                         stdout=subprocess.PIPE, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).astype(np.float64)


def place(buf, clip, peak_at, gain, start_window=None, end_window=None, fi=0.006, fo=0.03):
    env = np.abs(clip).max(axis=1)
    pk_idx = int(np.argmax(env))
    a = int(start_window * SR) if start_window is not None else 0
    b = int(end_window * SR) if end_window is not None else len(clip)
    b = min(b, len(clip)); a = max(0, min(a, pk_idx))
    seg = clip[a:b].copy()
    rel_pk = (pk_idx - a) / SR
    n = len(seg); fi_n = min(n, int(fi * SR)); fo_n = min(n, int(fo * SR))
    if fi_n > 0: seg[:fi_n] *= np.linspace(0, 1, fi_n)[:, None] ** 1.5
    if fo_n > 0: seg[-fo_n:] *= np.linspace(1, 0, fo_n)[:, None] ** 1.5
    idx0 = int(round((peak_at - rel_pk) * SR))
    i0, i1 = max(0, idx0), min(N, idx0 + n)
    if i1 > i0:
        s0 = i0 - idx0
        buf[i0:i1] += seg[s0:s0 + (i1 - i0)] * gain


def soft_eq(x):
    """零相位：40Hz 以下收掉，4.8kHz 以上温和衰减，保持空气感但不刺耳。"""
    n = len(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    hp = (f / 40) ** 2 / np.sqrt(1 + (f / 40) ** 4)
    lp = 1 / np.sqrt(1 + (f / 6500) ** 1.8)
    g = (hp * lp)[:, None]
    return np.fft.irfft(np.fft.rfft(x, axis=0) * g, n=n, axis=0)


# ---------- BGM ----------
bgm_full = decode(os.path.join(HERE, "bgm_alt.wav"))
bgm = soft_eq(bgm_full[int(OFFSET * SR): int(OFFSET * SR) + N].copy())
t = np.arange(N) / SR
fade_in = np.clip(t / 0.55, 0, 1) ** 1.7
fade_out = np.clip((DUR - t) / 4.20, 0, 1) ** 1.5
bgm *= (fade_in * fade_out)[:, None] * BGM_GAIN

# ---------- SFX（逐条跟动效对位；v6.2 时间线 DUR=40.0） ----------
clips = {k: decode(os.path.join(SFX, f"fs-{k}.mp3")) for k in
         ["701104", "878248", "370962", "878237", "859482", "560156", "878247"]}
sfx = np.zeros((N, 2))

# 片头 logo：轻 swish + 玻璃微光
place(sfx, clips["878248"], 0.08, 0.34, 0.0, 0.16, fi=0.004, fo=0.02)
place(sfx, clips["878247"], 0.22, 0.30, 0.0, 0.20, fi=0.004, fo=0.05)
# 标题入场 swish（1.56）+ 卡片 3D 翻起 whoosh（1.80–2.66）
place(sfx, clips["878248"], 1.54, 0.30, 0.0, 0.16, fi=0.004, fo=0.02)
place(sfx, clips["701104"], 2.10, 0.36, 0.26, 1.02)
# 标题退场（3.38–3.78）＋推近输入框 whoosh（3.40–4.15）
place(sfx, clips["878248"], 3.44, 0.20, 0.0, 0.16, fi=0.004, fo=0.02)
place(sfx, clips["701104"], 3.76, 0.50, 0.26, 1.20)
# 点击解析（5.44）+ 换结果页（5.80–6.04）
place(sfx, clips["370962"], 5.44, 0.60, fi=0.001, fo=0.003)
place(sfx, clips["878248"], 5.56, 0.44, 0.0, 0.16, fi=0.004, fo=0.02)
# 拉回结果构图 whoosh（5.75–6.60）
place(sfx, clips["701104"], 6.10, 0.38, 0.26, 1.05)
# 结果页滚到结果卡（6.16–6.86）
place(sfx, clips["701104"], 6.52, 0.20, 0.26, 0.95)

# 推进「只要声音」区块（7.90–8.45）
place(sfx, clips["701104"], 8.16, 0.40, 0.26, 1.05)
# 点击「提取音频 MP3」（8.70）
place(sfx, clips["370962"], 8.70, 0.58, fi=0.001, fo=0.003)
place(sfx, clips["878248"], 8.80, 0.36, 0.0, 0.16, fi=0.004, fo=0.02)
# 进度两跳（9.80 / 10.88）+ 转码（11.96）＋「音频已保存」落定（12.02）
for tt in (9.80, 10.88, 11.96):
    place(sfx, clips["878237"], tt, 0.15, 0.0, 0.10, fi=0.004, fo=0.04)
place(sfx, clips["878247"], 12.04, 0.40, 0.0, 0.20, fi=0.003, fo=0.05)

# 拉回封面构图（12.60–13.30）+ 点「封面」+ 封面大图展开（13.70）
place(sfx, clips["701104"], 12.95, 0.34, 0.26, 0.95)
place(sfx, clips["370962"], 13.70, 0.56, fi=0.001, fo=0.003)
place(sfx, clips["878248"], 13.82, 0.38, 0.0, 0.16, fi=0.004, fo=0.02)
# 切到另一种尺寸（14.70）
place(sfx, clips["370962"], 14.70, 0.40, fi=0.001, fo=0.003)
place(sfx, clips["878237"], 14.78, 0.26, 0.0, 0.12, fi=0.004, fo=0.04)
# 关掉封面大图（15.96）+ 滚回顶部（16.02–16.46）
place(sfx, clips["878248"], 16.04, 0.30, 0.0, 0.16, fi=0.004, fo=0.02)
place(sfx, clips["701104"], 16.22, 0.30, 0.26, 0.95)

# 点深色按钮（16.86）+ 径向擦除（16.90–17.64）
place(sfx, clips["370962"], 16.86, 0.58, fi=0.001, fo=0.003)
place(sfx, clips["701104"], 17.32, 0.34, 0.26, 0.95)
place(sfx, clips["878247"], 17.90, 0.28, 0.0, 0.20, fi=0.004, fo=0.08)
# 深色里缓慢推近：极轻的 air
place(sfx, clips["701104"], 18.40, 0.17, 0.26, 1.05)

# 翻折转场（19.16–19.72）：v1.7 → X
place(sfx, clips["701104"], 19.40, 0.46, 0.26, 1.05)
# X：点「生成 GIF」（21.02）→ 下原视频（22.14）→ 转 GIF（23.22）→ 已完成（23.30）
place(sfx, clips["370962"], 21.02, 0.58, fi=0.001, fo=0.003)
place(sfx, clips["878248"], 21.14, 0.38, 0.0, 0.16, fi=0.004, fo=0.02)
for tt in (22.16, 23.24):
    place(sfx, clips["878237"], tt, 0.16, 0.0, 0.10, fi=0.004, fo=0.04)
place(sfx, clips["878247"], 23.32, 0.42, 0.0, 0.20, fi=0.003, fo=0.05)
# 分享 GIF（23.96 按分享图标 → 24.02 气泡弹出 → 26.52 自动收起）
place(sfx, clips["370962"], 23.96, 0.52, fi=0.001, fo=0.003)
place(sfx, clips["878248"], 24.02, 0.30, 0.0, 0.16, fi=0.004, fo=0.02)
place(sfx, clips["878237"], 26.52, 0.16, 0.0, 0.10, fi=0.004, fo=0.04)

# 滑入转场（25.42–25.90）：X → YouTube
place(sfx, clips["701104"], 27.06, 0.46, 0.26, 1.05)
# YouTube：点 1440P 芯片（26.70）→ 点下载（27.46）→ 视频轨（27.50）→ 音频轨（28.60）→ 合并（29.70）→ 完成（30.74）
place(sfx, clips["370962"], 28.06, 0.44, fi=0.001, fo=0.003)
place(sfx, clips["878237"], 28.16, 0.22, 0.0, 0.12, fi=0.004, fo=0.04)
place(sfx, clips["370962"], 28.82, 0.58, fi=0.001, fo=0.003)
place(sfx, clips["878248"], 28.94, 0.38, 0.0, 0.16, fi=0.004, fo=0.02)
for tt in (29.98, 31.08, 32.06):
    place(sfx, clips["878237"], tt, 0.16, 0.0, 0.10, fi=0.004, fo=0.04)
place(sfx, clips["878247"], 32.12, 0.44, 0.0, 0.20, fi=0.003, fo=0.05)

# 卡片退场 whoosh（31.96–32.56）／卖点墙 32.46 叠化进
place(sfx, clips["701104"], 33.50, 0.58, 0.26, 1.20)
# 卖点能力墙：8 张卡片逐张翻起的轻点（32.68 + i×0.085）
for i in range(8):
    place(sfx, clips["878237"], 34.04 + i * 0.085, 0.22, 0.0, 0.12, fi=0.004, fo=0.04)
# 解压/双击/就用：轻 swish（36.26）
place(sfx, clips["878248"], 36.72, 0.26, 0.0, 0.16, fi=0.004, fo=0.02)
# 片尾 logo：riser → impact → shimmer（对位 39.72 落版，收尾到 42.9）
place(sfx, clips["859482"], 39.76, 0.22, 0.30, 1.00, fi=0.06, fo=0.08)
place(sfx, clips["560156"], 39.76, 0.40, 0.0, 0.95, fi=0.004, fo=0.22)
place(sfx, clips["878247"], 39.80, 0.34, 0.0, 0.20, fi=0.003, fo=0.05)

sfx *= 1.25

# ---------- 让位（ducking） ----------
blk = int(SR * 0.01); nb = N // blk
e = np.array([np.abs(sfx[i * blk:(i + 1) * blk]).max() for i in range(nb)])
e = np.clip(e / 0.30, 0, 1)
k = np.hanning(9); k /= k.sum(); e = np.convolve(e, k, "same")
ei = np.interp(np.arange(N) / blk, np.arange(nb) + 0.5, e)
duck = 1 - DUCK_DEPTH * ei
mix = bgm * duck[:, None] + sfx

peak = float(np.abs(mix).max())
print("pre-limit peak", round(peak, 3))
mix *= 0.94 / peak   # 峰值归一到 0.94（与上一版同响度，RMS ≈ -23.8 dB）


def rms_db(x):
    m = x.mean(axis=1)
    return round(float(20 * np.log10(np.sqrt(np.mean(m ** 2)) + 1e-9)), 1)


print("rms: bgm", rms_db(bgm), "sfx", rms_db(sfx), "mix", rms_db(mix))
print("peaks: bgm", round(float(np.abs(bgm).max()), 3), "sfx", round(float(np.abs(sfx).max()), 3), "mix", round(float(np.abs(mix).max()), 3))
m = mix.mean(axis=1); hop = SR // 2
r = [20 * np.log10(np.sqrt(np.mean(m[i:i + hop] ** 2)) + 1e-9) for i in range(0, N - hop, hop)]
print("RMS per 0.5s:")
for i in range(0, len(r), 10):
    print(f"{i*0.5:5.1f}s", " ".join(f"{v:.0f}" for v in r[i:i + 10]))
out = np.clip(mix, -1, 1)
with wave.open(os.path.join(HERE, "mix.wav"), "wb") as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes((out * 32767).astype(np.int16).tobytes())
print("mix.wav written")
subprocess.run([FF, "-y", "-v", "error", "-i", os.path.join(HERE, "mix.wav"), "-c:a", "libmp3lame", "-b:a", "160k", "-ar", "44100", os.path.join(HERE, "mix_preview.mp3")], check=True)
print("mix_preview.mp3 written")


# ---------- 打字键盘音（合成，zsh 手感的轻 tick） ----------
def _key_tick(seed):
    rng = np.random.default_rng(seed)
    n = int(0.028 * SR)
    tt = np.arange(n) / SR
    body = np.sin(2 * np.pi * (1850 + rng.integers(-140, 160)) * tt) * np.exp(-tt / 0.0035)
    body += 0.6 * np.sin(2 * np.pi * (3200 + rng.integers(-260, 260)) * tt) * np.exp(-tt / 0.0022)
    nz = rng.normal(0, 1, n) * np.exp(-tt / 0.0028)
    # 简易带通，去掉低频与超高频
    f = np.fft.rfftfreq(n, 1 / SR)
    bp = (f / 900) ** 2 / np.sqrt(1 + (f / 900) ** 4) * 1 / np.sqrt(1 + (f / 7000) ** 4)
    nz = np.fft.irfft(np.fft.rfft(nz) * bp, n=n)
    thump = 0.35 * np.sin(2 * np.pi * 150 * tt) * np.exp(-tt / 0.010)
    x = body * 0.5 + nz * 1.2 + thump
    x *= np.linspace(0, 1, n) ** 0.35
    x = x.astype(np.float64)
    x /= max(1e-9, np.abs(x).max())
    return np.stack([x, x], axis=1)


LINK_LEN = 31
for i in range(LINK_LEN):
    tt = 4.34 + (i + 0.5) * (5.22 - 4.34) / LINK_LEN - 0.02
    rng = np.random.default_rng(1000 + i)
    g = 0.26 * float(rng.uniform(0.72, 1.0))
    tick = _key_tick(2000 + i)
    i0 = int(round(tt * SR)); i1 = min(N, i0 + len(tick))
    if i1 > i0:
        sfx[i0:i1] += tick[: i1 - i0] * g
