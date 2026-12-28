#!/usr/bin/env python3
"""把 tools/index.tpl.html + tools/app.css + assets/*.jpg + audio/mix_preview.mp3 组装成 index.html。

v7：界面全部是原生 DOM（不再有 shot_*.jpg 截图拼贴）；assets 只作为内容素材（海报/封面/缩略图/头像）。
占位符：
  {{APP_CSS}}                     -> tools/app.css 原文
  {{IMG_COVER}} {{IMG_COVER576}}  -> 1280×720 海报 / 576×720 第二尺寸封面
  {{IMG_X1}} {{IMG_X2}} {{IMG_X3}}-> X 三张动图缩略
  {{IMG_XCOVER}} {{IMG_YTCOVER}}  -> X / YouTube 视频封面
  {{IMG_AVATAR}}                  -> 头像
  {{AUDIO}}                       -> audio/mix_preview.mp3 (base64)

用法: python3 tools/build_index.py
"""
import base64
import os

HERE = os.path.dirname(os.path.abspath(__file__))
V7 = os.path.dirname(HERE)
ASSETS = os.path.join(V7, "assets")
AUDIO = os.path.join(V7, "audio", "mix_preview.mp3")
TPL = os.path.join(HERE, "index.tpl.html")
CSS = os.path.join(HERE, "app.css")
OUT = os.path.join(V7, "index.html")


def b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


tpl = open(TPL, encoding="utf-8").read()
assert "{{APP_CSS}}" in tpl, "{{APP_CSS}}"
tpl = tpl.replace("{{APP_CSS}}", open(CSS, encoding="utf-8").read())

imgs = {
    "{{IMG_COVER}}": "cover.jpg",
    "{{IMG_COVER576}}": "cover_576.jpg",
    "{{IMG_X1}}": "x1.jpg",
    "{{IMG_X2}}": "x2.jpg",
    "{{IMG_X3}}": "x3.jpg",
    "{{IMG_XCOVER}}": "xcover.jpg",
    "{{IMG_YTCOVER}}": "ytcover.jpg",
    "{{IMG_AVATAR}}": "avatar.jpg",
}
for k, name in imgs.items():
    assert k in tpl, k
    p = os.path.join(ASSETS, name)
    tpl = tpl.replace(k, "data:image/jpeg;base64," + b64(p))

assert "{{AUDIO}}" in tpl, "{{AUDIO}}"
tpl = tpl.replace("{{AUDIO}}", "data:audio/mpeg;base64," + b64(AUDIO))

assert "{{" not in tpl, "unreplaced placeholder"
with open(OUT, "w", encoding="utf-8") as f:
    f.write(tpl)
print("written", OUT, round(os.path.getsize(OUT) / 1e6, 2), "MB")
