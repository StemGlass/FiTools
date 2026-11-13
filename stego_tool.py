#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FiTools —— 一个简单的文件隐写小工具（纯标准库实现）。

名字取「FiTools丹书」的老典故：古人把密信塞进鱼肚子里递出去。
这工具干的是同一件事，只不过鱼是人家的视频和图片。

原理（参考 cenglin123/SteganographierGUI 的「拼接法」）：
  1. 把要隐藏的文件/文件夹打包成一个普通 ZIP；
  2. 把 ZIP 直接拼接到外壳文件（视频 或 图片）的末尾；
  3. 播放器/看图软件读到各自的结束标记就停了，所以外观还是正常的视频/图片；
     而把后缀名改成 .zip 后，WinRAR / 7-Zip / Bandizip 依然能从结尾找到压缩包并解压。

  解除隐写时反向操作：从文件尾扫出 ZIP 的目录记录(EOCD)，算出 ZIP 的起始偏移，
  把这段字节切出来解压即可 —— 所以即使末尾被「哈希修改器」追加了垃圾字节也能识别。

  哈希修改器：在文件末尾追加若干随机字节，让 MD5/SHA256 改变（防止炸链牵连原文件）。

GUI：双击运行（不带参数）或 `python stego_tool.py gui`
CLI：见 `python stego_tool.py --help`
"""

from __future__ import annotations

import argparse
import getpass
import base64
import hashlib
import hmac
import io
import json
import math
import os
import random
import re
import secrets
import shutil
import struct
import sys
import tempfile
import threading
import time
import traceback
import zipfile
import zlib
from pathlib import Path
from typing import Callable, Optional

APP_NAME = "FiTools"
APP_VERSION = "4.0.0"
APP_TITLE = f"{APP_NAME} v{APP_VERSION}"

# 窗口/任务栏图标：PyInstaller 的 --icon 只改 exe 文件本身的图标，
# 窗口图标得程序自己设，否则任务栏会显示 Tk 默认的羽毛笔。
ICON_NAME = "fitools.ico"


def resource_path(name: str) -> Optional[Path]:
    """找随程序分发的资源文件（打包后 / 直接跑脚本两种情况都照顾到）。"""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:                                  # PyInstaller 解包目录
        candidates.append(Path(meipass) / name)
    here = Path(__file__).resolve().parent
    candidates.append(here / name)               # 脚本模式：和 .py 放一起
    candidates.append(here / "_build" / name)    # 打包脚本生成的临时位置
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


# --------------------------------------------------------------------------- #
# 界面配置：「⑥ 界面」页签里能可视化地改配色 / 字体 / 窗口大小 / 页签名，
# 结果保存在 %APPDATA%\FiTools\ui.json，下次启动自动套用。
# --------------------------------------------------------------------------- #
UI_PRESETS: dict = {
    "模板粉": {"accent": "#e0716f", "bg": "#fcecec", "muted": "#9a8585",
               "header_text": "#f7dede", "fg": "#675555",
               "field": "#fecccb", "card": "#f5ebea",
               "btn_bg": "#fbc3c2", "border": "#d9adac"},
    # 照着编辑器里那段 Maya 表达式取的色：底色 #1e1e1e、正文 #d4d4d4、
    # 数字绿 #b5cea8、字符串橙 #ce9178、关键字紫 #c586c0。
    # 主色挑的是类型名那个青绿，当光标看。
    "CMD": {"accent": "#4ec9b0", "bg": "#1e1e1e", "muted": "#9a9a9a",
            "header_text": "#d4d4d4", "fg": "#d4d4d4",
            "field": "#2d2d2d", "card": "#252526",
            "btn_bg": "#333333", "border": "#3f3f46"},
    "紫夜": {"accent": "#6b4fa8", "bg": "#f5f2fb", "muted": "#6a607a",
             "header_text": "#e0d6f5", "fg": "#2a2436",
             "field": "#ffffff", "card": "#ffffff",
             "btn_bg": "#ece5f8", "border": "#d8cdee"},
}

UI_FONTS = ["Microsoft YaHei UI", "微软雅黑", "SimHei", "SimSun", "Consolas"]

UI_REV = 3          # 配置版本：升级后老配置自动重置成新皮肤

UI_DEFAULTS: dict = {
    "ui_rev": UI_REV,
    "accent": "#e0716f",
    "bg": "#fcecec",
    "muted": "#9a8585",
    "header_text": "#f7dede",
    "fg": "#675555",
    "field": "#fecccb",       # 输入条底色（样板里那根粉色长条）
    "card": "#f5ebea",        # 卡片底色（日志区）
    "btn_bg": "#fbc3c2",      # 按钮底色
    "border": "#d9adac",      # 卡片描边
    "font_family": "SimSun",
    "font_size": 11,
    "window_w": 900,
    "window_h": 720,
    "radius": 16,          # 圆角半径（自绘控件的弯角大小）
    "pad": 18,             # 页签内容四周留白
    "gap": 12,             # 行间距
    "btn_h": 40,           # 按钮高度
    "field_h": 38,         # 输入框/下拉框高度
    "pulse": False,        # 点阵呼吸动画（默认关，省电）
    "tab_titles": ["① 隐写", "② 解除隐写", "③ 哈希修改器",
                   "④ 多面体", "⑤ 界面", "⑥ 说明"],
}


def _hex_to_rgb(hex_color: str) -> tuple:
    value = hex_color.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return (0, 0, 0)


def _rgb_to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in rgb)


def _shift_light(hex_color: str, delta: int) -> str:
    """整体调亮（delta>0）或调暗（delta<0），用来算按钮的 hover/按下色。"""
    return _rgb_to_hex(tuple(v + delta for v in _hex_to_rgb(hex_color)))


def _mix(color_a: str, color_b: str, ratio: float) -> str:
    """把 color_a 往 color_b 混 ratio（0~1），用于禁用态的柔和色。"""
    a, b = _hex_to_rgb(color_a), _hex_to_rgb(color_b)
    return _rgb_to_hex(tuple(x + (y - x) * ratio for x, y in zip(a, b)))


def _is_dark(hex_color: str) -> bool:
    """按背景色亮度判断是不是深色主题（决定输入框/文字的配色）。"""
    r, g, b = _hex_to_rgb(hex_color)
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128


# ---------------- 自绘控件（整套皮肤） ----------------
#
# tkinter 自带的按钮、输入框、下拉框都是直角的，想要圆角只能自己在 Canvas 上画。
# 这里的思路：外层 Canvas 负责画圆角背景 + 边框，真正干活的控件（tk.Entry /
# ttk.Combobox）去掉边框后嵌在中间，看上去就是一个圆角输入框。
# 所有控件都从同一个 palette 字典取色，主题一变就统一重画。

import tkinter as tk
import tkinter.font as _tkfont
from tkinter import colorchooser, filedialog, messagebox, ttk


def _palette_from(cfg: dict) -> dict:
    """把界面配置翻译成自绘控件直接能用的颜色表。

    field / card / btn_bg / border / fg 这几个键如果配置里写了就用写死的色，
    没写就按 bg+muted 推一个协调的色 —— 这样主题既能“一键换色”，也能精确指定。
    """
    bg = cfg["bg"]
    accent = cfg["accent"]
    muted = cfg["muted"]
    dark = _is_dark(bg)

    def pick(key: str, fallback: str) -> str:
        value = cfg.get(key)
        return value if isinstance(value, str) and value.strip() else fallback

    field = pick("field", _mix(bg, "#ffffff", 0.09) if dark else "#ffffff")
    return {
        "dark": dark,
        "bg": bg,
        "accent": accent,
        "muted": muted,
        "fg": pick("fg", "#eef2f7" if dark else "#1d2733"),
        "field": field,
        "field_fg": pick("fg", "#eef2f7" if dark else "#1d2733"),
        "border": pick("border", _mix(muted, bg, 0.45)),
        "border_strong": _mix(muted, bg, 0.25),
        "card": pick("card", _mix(bg, "#ffffff" if dark else "#000000", 0.06)),
        "accent_text": "#ffffff",
        "btn_bg": pick("btn_bg", _mix(bg, "#ffffff" if dark else "#000000", 0.10)),
        "radius": int(cfg.get("radius", 10)),
        "btn_h": int(cfg.get("btn_h", 34)),
        "field_h": int(cfg.get("field_h", 34)),
        "pad": int(cfg.get("pad", 14)),
        "gap": int(cfg.get("gap", 7)),
        "font_family": cfg.get("font_family", "Microsoft YaHei UI"),
        "font_size": int(cfg.get("font_size", 10)),
    }


def _round_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list:
    """圆角矩形的顶点序列（配合 create_polygon 的 smooth=True 用）。"""
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + r, y1, x2 - r, y1, x2 - r, y1,
        x2, y1, x2, y1 + r, x2, y1 + r,
        x2, y2 - r, x2, y2 - r, x2, y2,
        x2 - r, y2, x2 - r, y2,
        x1 + r, y2, x1 + r, y2, x1, y2,
        x1, y2 - r, x1, y2 - r,
        x1, y1 + r, x1, y1 + r, x1, y1,
        x1 + r, y1,
    ]


class _Painted:
    """所有自绘控件的共同点：拿着 palette 引用，主题变了跟着重画。"""

    def __init__(self, palette: dict) -> None:
        self.pal = palette

    def _font(self, size_delta: int = 0) -> tuple:
        return (self.pal["font_family"], max(6, self.pal["font_size"] + size_delta))

    def _measure(self, text: str, size_delta: int = 0) -> int:
        font = _tk_font(self.pal["font_family"],
                        max(6, self.pal["font_size"] + size_delta))
        return int(font.measure(text or "") * _TEXT_SCALE) + 2

    def _throttled_draw(self, _event=None) -> None:
        """尺寸刚变时别立刻重画。

        拖窗口边缘时 Tk 会连续发 Configure，一帧里几十个 Canvas 同时
        delete+重建，就是卡顿的来源。这里把「画」合并成每 70ms 最多一次。
        """
        if getattr(self, "_redraw_job", None) is not None:
            return                      # 已经排上队了，等那一发就行
        try:
            self._redraw_job = self.after(70, self._flush_redraw)
        except tk.TclError:
            self._redraw_job = None

    def _cancel_redraw(self) -> None:
        job = getattr(self, "_redraw_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
            self._redraw_job = None

    def _flush_redraw(self) -> None:
        self._redraw_job = None
        try:
            self._draw()
        except tk.TclError:
            pass

    @staticmethod
    def _px(value: int, fallback: int) -> int:
        """拿控件真实尺寸，还没布局好（winfo_* 返回 1）时用 fallback。

        直接写 `winfo_width() or X` 是个坑：未映射时它返回的是 1 而不是 0，
        `1 or X` 得到 1，自绘内容就全挤到左上角去了（页签头漂移就是这么来的）。
        """
        return int(value) if int(value) > 1 else int(fallback)


# Tk 的 font.measure() 只按逻辑像素算，实际渲染（尤其高 DPI 缩放时）会宽一些，
# 按原值排版就会看着像「字被切掉一点」，所以统一放一点余量。
_TEXT_SCALE = 1.16

_DOT_STEP = 26          # 点阵网格间距（像素）：越大越疏
_DOT_SEED = 7
_DOT_INK = "#2a1010"    # 点的最深色：浅底上往这个颜色混
_DOT_PULSE_AMP = 0.38    # 呼吸幅度：半径最多涨跌 38%
_DOT_PULSE_STEP = 0.30   # 每帧相位增量
_DOT_PULSE_MS = 83       # 呼吸帧间隔（约 12 fps；位图换帧很便宜，再快也没必要）
_DOT_PULSE_SLICES = 3    # 每帧只更新 1/3 的点（整批改 1300 个坐标要 30ms，太贵）
_DOT_RESIZE_DELAY = 300  # 拖边框时最多每 300 ms 重建一次点阵（重建一次要 70 ms+）


_DOT_CACHE: dict = {}       # (gx, gy, bg, ink) -> (半径, 相位, 混色比例)


def _dot_spec(gx: int, gy: int, bg: str, ink: str,
              strength: float = 1.0) -> tuple:
    """同一个格子永远算出同样的 (半径, 颜色, 呼吸相位)。"""
    key = (gx, gy, bg, ink)
    hit = _DOT_CACHE.get(key)
    if hit is None:
        rng = random.Random((_DOT_SEED * 7919) ^ (gx * 104729) ^ (gy * 15485863))
        # 掺几个 0：这些格子干脆不长点。网格没动，所以不是变稀，是透了口气
        r = rng.choice((0.0, 0.0, 0.0, 1.2, 1.5, 1.9, 2.4, 3.0, 3.8))
        ratio = rng.uniform(0.05, 0.55)
        phase = rng.uniform(0.0, math.tau)
        hit = (r, ratio, phase)
        if len(_DOT_CACHE) > 40000:      # 别无限长
            _DOT_CACHE.clear()
        _DOT_CACHE[key] = hit
    r, ratio, phase = hit
    return r, _mix(bg, ink, ratio * strength), phase


def _paint_dots(canvas, offset: tuple, w: int, h: int, palette: dict,
                strength: float = 1.0, phase: float = 0.0,
                tags: str = "dots", clip_top=None) -> None:
    """在 canvas 的 (0,0)-(w,h) 区域里撒点阵。

    点是**规则分布在一个不可见网格上**的：每个格子的正中央一个点，
    位置不随机，随机的只有大小和颜色 —— 所以看着像一层细密的沙纸。
    格子按「世界坐标」编号，这样背景那张大 Canvas 和上面每个小标签
    各自画自己的那一块，接缝处能严丝合缝地对上。
    offset 是这个控件左上角相对主窗口的位置；
    strength 用来把文字底下的点压淡，免得糊在字上。
    """
    if w <= 1 or h <= 1 or strength <= 0:
        return
    ox, oy = offset
    bg = palette["bg"]
    ink = "#ffffff" if palette.get("dark") else _DOT_INK
    step = _DOT_STEP
    half = step / 2.0
    for gy in range(int(oy // step) - 1, int((oy + h) // step) + 2):
        for gx in range(int(ox // step) - 1, int((ox + w) // step) + 2):
            r, color, ph = _dot_spec(gx, gy, bg, ink, strength)
            if r <= 0:                   # 这个格子不画：网格还是那么密，只是透气
                continue
            if phase:
                r = r * (1.0 + _DOT_PULSE_AMP * math.sin(phase + ph))
            x = gx * step + half - ox
            y = gy * step + half - oy
            if x + r < 0 or y + r < 0 or x - r > w or y - r > h:
                continue
            if clip_top is not None and y - r < clip_top:
                continue
            canvas.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="",
                               tags=tags)


_DOT_FRAMES = 12         # 呼吸动画最多预渲染几张图（换帧只要 0.5ms）
_DOT_FRAME_BUDGET = 24 * 1024 * 1024   # 所有帧加起来别超这个字节数，超了就少存几张


def _render_dots_ppm(w: int, h: int, offset: tuple, palette: dict,
                     phase: float = 0.0) -> bytes:
    """把这一屏点阵直接算成 PPM 像素数据（纯标准库，不依赖 Pillow）。

    跟 _paint_dots 画的是同一样东西，区别是这里算的是像素：
    Canvas 里一千多个图元换成一张图，重画就从「一千多次调用」变成「贴一次图」。
    """
    if w <= 0 or h <= 0:
        return b""
    r0, g0, b0 = _hex_to_rgb(palette["bg"])
    buf = bytearray(bytes((r0, g0, b0)) * (w * h))
    ink = "#ffffff" if palette.get("dark") else _DOT_INK
    rgb_cache = {}
    step = _DOT_STEP
    half = step / 2.0
    ox, oy = offset
    for gy in range(int(oy // step) - 1, int((oy + h) // step) + 2):
        for gx in range(int(ox // step) - 1, int((ox + w) // step) + 2):
            r, color, ph = _dot_spec(gx, gy, palette["bg"], ink, 1.0)
            if r <= 0:                   # 这个格子不画
                continue
            if phase:
                r = r * (1.0 + _DOT_PULSE_AMP * math.sin(phase + ph))
            rr = max(0.6, r)
            cx = int(gx * step + half - ox)
            cy = int(gy * step + half - oy)
            px = rgb_cache.get(color)
            if px is None:
                px = bytes(_hex_to_rgb(color))
                rgb_cache[color] = px
            span_all = int(rr + 0.999)
            for dy in range(-span_all, span_all + 1):
                y = cy + dy
                if y < 0 or y >= h:
                    continue
                span = int(math.sqrt(max(0.0, rr * rr - dy * dy)))
                x0 = max(0, cx - span)
                x1 = min(w - 1, cx + span)
                if x1 < x0:
                    continue
                start = (y * w + x0) * 3
                buf[start:start + (x1 - x0 + 1) * 3] = px * (x1 - x0 + 1)
    return b"P6\n%d %d\n255\n" % (w, h) + bytes(buf)


def _photo_from_ppm(data: bytes):
    """PPM 字节 -> tk.PhotoImage。Tk 的 data= 不认 PPM，只好借临时文件。"""
    if not data:
        return None
    fd, path = tempfile.mkstemp(suffix=".ppm")
    os.close(fd)
    try:
        with open(path, "wb") as fp:
            fp.write(data)
        return tk.PhotoImage(file=path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


_FONT_CACHE: dict = {}


def _tk_font(family: str, size: int, bold: bool = False):
    """取 tkinter 字体对象（带缓存）。

    量字宽、取行高时如果每次都 new 一个 Font，Tk 要重新建字体句柄，
    一百多个自绘控件一起重画时就是几十毫秒 —— 缓存住就没这开销了。
    """
    key = (family, int(size), bool(bold))
    font = _FONT_CACHE.get(key)
    if font is None:
        font = _tkfont.Font(family=family, size=key[1],
                            weight="bold" if bold else "normal")
        _FONT_CACHE[key] = font
    return font


def _window_offset(widget) -> tuple:
    """控件左上角相对主窗口的位置；还没映射时给 (0,0)。"""
    try:
        top = widget.winfo_toplevel()
        return (widget.winfo_rootx() - top.winfo_rootx(),
                widget.winfo_rooty() - top.winfo_rooty())
    except (tk.TclError, AttributeError):
        return (0, 0)


class DotBackground(tk.Canvas, _Painted):
    """铺在页签最底层的点阵背景：大小、深浅随机的小圆点，像撒了一层细沙。

    做法是在页签里先 place 一张铺满的 Canvas，之后建的控件都盖在它上面，
    于是控件之间的空隙里露出点阵 —— 不需要重排任何布局。
    文字标签（RoundLabel）自己也会补画同样坐标的点，所以文字周围也有点。
    """

    def __init__(self, master, palette: dict, seed: int = 0, **kw) -> None:
        tk.Canvas.__init__(self, master, highlightthickness=0, bd=0,
                           bg=palette["bg"], **kw)
        _Painted.__init__(self, palette)
        self._seed = seed
        self._last = (0, 0)
        self._pending = None
        self._frames: list = []      # 预渲染好的几张点阵图，呼吸时轮着贴
        self._frame_index = 0
        self._image_item = None
        self.bind("<Configure>", self._on_configure)

    # ---- 尺寸变化：等拖完了再重建 ----
    def _on_configure(self, _event=None) -> None:
        """拖边框时 Configure 每帧都来；整屏重建 1600 多个点要 70ms，所以拖完再画。

        做法是「一直往后推」：只要还在拖，定时器就被重置，一次也不重建；
        手一松，_DOT_RESIZE_DELAY 毫秒后画一次。
        """
        if self._last != (0, 0):
            # 拖边框期间先不画点：留着旧图会错位，重画又太贵，先露底色最省
            self._frames = []
            self._image_item = None
            try:
                self.delete("all")
            except tk.TclError:
                pass
        if self._pending is not None:
            try:
                self.after_cancel(self._pending)
            except tk.TclError:
                pass
        self._pending = self.after(_DOT_RESIZE_DELAY, self._rebuild)

    def _rebuild(self) -> None:
        self._pending = None
        self.redraw()

    def refresh(self, palette: Optional[dict] = None) -> None:
        """换主题时重画（颜色跟着 palette 走）。"""
        if palette is not None:
            self.pal = palette
            self.configure(bg=palette["bg"])
        self._last = (0, 0)
        self.redraw()

    def redraw(self, frames: int = 0) -> None:
        """把整屏点阵算成位图贴上来：一张图代替一千多个圆，重画只要贴图的时间。"""
        w = self._px(self.winfo_width(), 0)
        h = self._px(self.winfo_height(), 0)
        if w <= 0 or h <= 0:
            return
        self._last = (w, h)
        self.delete("all")
        self._frames = []
        self._frame_index = 0
        self._image_item = None
        ox, oy = _window_offset(self)
        if frames <= 0:
            if _DOT_PULSE_MS <= 0:
                frames = 1
            else:                        # 每帧占 w*h*4 字节，按预算反推能存几张
                frames = int(_DOT_FRAME_BUDGET // max(1, w * h * 4))
                frames = max(4, min(_DOT_FRAMES, frames))
        self._want = max(1, frames)
        self._render_at(0, w, h, ox, oy)

    def _render_at(self, index: int, w: int, h: int, ox: int, oy: int) -> None:
        """一帧一帧地生成：先贴第一帧让界面立刻有图，剩下的塞进事件队列慢慢补。"""
        if not self.winfo_exists():
            return
        want = self._want
        phase = index * (2 * math.pi / want) if want > 1 else 0.0
        try:
            photo = _photo_from_ppm(_render_dots_ppm(w, h, (ox, oy), self.pal, phase))
            if photo is None:
                raise tk.TclError("empty")
        except (tk.TclError, OSError, MemoryError):
            if index == 0:               # 位图走不通就退回逐点画
                _paint_dots(self, (ox, oy), w, h, self.pal)
            return
        self._frames.append(photo)
        if index == 0:
            self._image_item = self.create_image(0, 0, anchor="nw",
                                                 image=photo, tags="dots")
        if index + 1 < want:
            self.after(24, lambda: self._render_at(index + 1, w, h, ox, oy))

    def pulse(self, phase: float, slice_index: int = 0) -> None:
        """呼吸：直接换一张预渲染好的图（0.5ms），不再逐个改坐标。"""
        count = len(self._frames)
        if count < 2 or self._pending is not None:
            return
        index = int(phase / (2 * math.pi / count)) % count
        if index == self._frame_index:
            return
        self._frame_index = index
        try:
            self.itemconfig(self._image_item, image=self._frames[index])
        except tk.TclError:
            pass


class RoundLabel(tk.Canvas, _Painted):
    """背景上的文字（不是实心块），所以点阵能从字周围透出来。

    tk.Label 会铺一整块背景色挡住点阵，所以这里自己量字宽、手工折行再画。
    """

    def __init__(self, master, text: str = "", palette: dict = None, fg: str = None,
                 wraplength: int = 0, justify: str = "left", bold: bool = False,
                 size_delta: int = 0, **kw) -> None:
        palette = palette or {}
        tk.Canvas.__init__(self, master, highlightthickness=0, bd=0,
                           bg=palette.get("bg", "white"), **kw)
        _Painted.__init__(self, palette)
        self._text = text
        self._fg_is_default = fg is None
        self._fg = fg or palette.get("fg", "black")
        self._wrap = int(wraplength or 0)
        self._justify = justify
        self._bold = bold
        self._size_delta = size_delta
        self._lines: list = []
        self._growing = False
        self.bind("<Configure>", self._throttled_draw)
        self._relayout()

    # ---- 文字排版 ----
    def _font(self, size_delta: int = 0, bold: bool = False) -> tuple:
        family = self.pal.get("font_family", "Microsoft YaHei UI")
        size = max(6, self.pal.get("font_size", 10) + size_delta)
        return (family, size, "bold") if bold else (family, size)

    def _measure(self, text: str, size_delta: int = 0) -> int:
        font = _tk_font(self.pal.get("font_family", "Microsoft YaHei UI"),
                        max(6, self.pal.get("font_size", 10) + size_delta),
                        bold=self._bold)
        return int(font.measure(text or "") * _TEXT_SCALE) + 2

    def _font_spec(self) -> tuple:
        return self._font(self._size_delta, bold=self._bold)

    def _line_height(self) -> int:
        font = _tk_font(self.pal.get("font_family", "Microsoft YaHei UI"),
                        max(6, self.pal.get("font_size", 10) + self._size_delta),
                        bold=self._bold)
        return font.metrics("linespace") + 4

    def _wrap_lines(self) -> list:
        text = self._text or ""
        if not text:
            return []
        limit = self._wrap
        out: list = []
        for para in str(text).split("\n"):
            if limit <= 0:
                out.append(para)
                continue
            line = ""
            for ch in para:
                trial = line + ch
                if line and self._measure(trial, self._size_delta) > limit:
                    out.append(line)
                    line = ch
                else:
                    line = trial
            out.append(line)
        return out

    def _relayout(self) -> None:
        self._lines = self._wrap_lines()
        line_h = self._line_height()
        if self._lines:
            widest = max(self._measure(s, self._size_delta) for s in self._lines)
            height = len(self._lines) * line_h
        else:
            widest, height = 0, line_h
        widest = min(widest + 12, self._wrap) if self._wrap else widest + 12
        try:
            self.configure(width=max(1, widest), height=max(16, height))
        except tk.TclError:
            pass
        self._draw()

    # ---- 绘制 ----
    def _draw(self) -> None:
        try:
            w = self.winfo_width()
            h = self.winfo_height()
        except tk.TclError:
            return
        self.delete("dots")
        # 标签底下也要有点，不然这块就是个纯色方块、把点阵挡了
        _paint_dots(self, _window_offset(self), self._px(w, 0), self._px(h, 0),
                    self.pal, strength=0.60)
        self.delete("txt")
        if not self._lines:
            return
        font = self._font_spec()
        line_h = self._line_height()
        y = max(0, (h - len(self._lines) * line_h) // 2)
        for line in self._lines:
            if self._justify == "center":
                self.create_text(w // 2, y, text=line, anchor="n", font=font,
                                 fill=self._fg or self.pal["fg"], tags="txt")
            else:
                self.create_text(0, y, text=line, anchor="nw", font=font,
                                 fill=self._fg or self.pal["fg"], tags="txt")
            y += line_h
        self._fit_width(w)

    def _fit_width(self, wid: int) -> None:
        """按真实渲染宽度兜底：估算偏窄时把画布撑开，免得字被切。

        只在自动排版的（没设 wraplength）标签上做，免得破坏了手工折行。
        """
        if self._wrap or self._growing or wid <= 1:
            return
        box = self.bbox("txt")
        if not box or box[2] + 4 <= wid:
            return
        self._growing = True
        try:
            self.configure(width=box[2] + 8)
        finally:
            self.after(40, self._release_grow)

    def _release_grow(self) -> None:
        self._growing = False

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
            try:
                self.configure(bg=palette["bg"])
            except tk.TclError:
                pass
            if self._fg_is_default:
                self._fg = palette.get("fg", self._fg)
        self._relayout()

    def configure(self, cnf=None, **kw):
        if cnf is not None:
            kw = {**(cnf if isinstance(cnf, dict) else {}), **kw}
        changed = False
        if "text" in kw:
            self._text = str(kw.pop("text"))
            changed = True
        for key in ("fg", "foreground"):
            if key in kw:
                self._fg = kw.pop(key)
                changed = True
        if kw:
            tk.Canvas.configure(self, **kw)
        if changed:
            self._relayout()

    config = configure


class RoundButton(tk.Canvas, _Painted):
    """圆角按钮。按钮的禁用/悬停/按下都是自己画的，所以颜色能跟主题走。"""

    def __init__(self, parent, text: str = "", command=None, palette: dict = None,
                 primary: bool = False, width: int = None, height: int = None,
                 min_width: int = 96) -> None:
        tk.Canvas.__init__(self, parent, highlightthickness=0, bd=0,
                           bg=palette["bg"], cursor="hand2")
        _Painted.__init__(self, palette)
        self.text = text
        self.command = command
        self.primary = primary
        self.state_name = "normal"     # normal / disabled
        self._hover = False
        self._press = False
        self._fixed_width = width
        self._height = height or palette["btn_h"]
        self.configure(height=self._height, width=self._calc_width())
        self.bind("<Configure>", self._throttled_draw)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    # ---- 兼容 ttk.Button 的口子 ----
    def cget(self, key):
        if key == "text":
            return self.text
        if key == "state":
            return self.state_name
        return tk.Canvas.cget(self, key)

    def configure(self, **kw):
        if "text" in kw:
            self.text = kw.pop("text")
            self.configure(width=self._calc_width())
        if "state" in kw:
            self.state_name = kw.pop("state")
        if kw:
            tk.Canvas.configure(self, **kw)
        self._draw()

    config = configure

    def _calc_width(self) -> int:
        if self._fixed_width:
            return self._fixed_width
        return max(96, self._measure(self.text) + 44)

    def _colors(self) -> tuple:
        pal = self.pal
        if self.state_name == "disabled":
            base = _mix(pal["muted"], pal["bg"], 0.55)
            return base, _mix(pal["muted"], pal["bg"], 0.55), pal["muted"]
        if self.primary:
            base = pal["accent"]
            if self._press:
                base = _shift_light(base, -22)
            elif self._hover:
                base = _shift_light(base, 18)
            return base, base, pal["accent_text"]
        base = pal["btn_bg"]
        if self._press:
            base = _shift_light(base, -14 if not pal["dark"] else 14)
        elif self._hover:
            base = _mix(base, pal["accent"], 0.22)
        return base, pal["border_strong"], pal["fg"]

    def _draw(self) -> None:
        self.delete("all")
        # 至少画下文字那么宽，否则字号调大后文字会顶出圆角框
        w = max(self._px(self.winfo_width(), 0), self._calc_width())
        # 高度是构造时定死的，别读 winfo_height()：换肤那会儿布局还没走完，
        # 它可能返回 35 这种半吊子值，照它画出来的圆角框就少半截（下半是背景色）。
        h = self._height
        fill, outline, fg = self._colors()
        self.create_polygon(_round_points(1, 1, w - 1, h - 1, self.pal["radius"]),
                            fill=fill, outline=outline, width=1, smooth=True)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self._font())

    def _on_enter(self, _event) -> None:
        if self.state_name == "disabled":
            return
        self._hover = True
        self._draw()

    def _on_leave(self, _event) -> None:
        self._hover = False
        self._press = False
        self._draw()

    def _on_press(self, _event) -> None:
        if self.state_name == "disabled":
            return
        self._press = True
        self._draw()

    def _on_release(self, event) -> None:
        if self.state_name == "disabled":
            return
        was_press = self._press
        self._press = False
        self._draw()
        if not was_press:
            return
        inside = (0 <= event.x <= self._px(self.winfo_width(), 1)
                  and 0 <= event.y <= self._px(self.winfo_height(), 1))
        if inside and self.command:
            self.command()

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
        self.configure(bg=self.pal["bg"])
        self.configure(width=self._calc_width())
        self._draw()


class RoundEntry(tk.Canvas, _Painted):
    """圆角输入框：Canvas 画边框，真正的输入活儿交给内嵌的 tk.Entry。"""

    def __init__(self, parent, textvariable=None, palette: dict = None,
                 show: str = "", width: int = None) -> None:
        tk.Canvas.__init__(self, parent, highlightthickness=0, bd=0,
                           bg=palette["bg"], height=palette["field_h"])
        if width:
            self.configure(width=width)
        _Painted.__init__(self, palette)
        self.var = textvariable
        self.inner = tk.Entry(self, textvariable=textvariable, bd=0, relief="flat",
                              highlightthickness=0, bg=palette["field"],
                              fg=palette["field_fg"],
                              insertbackground=palette["field_fg"],
                              font=self._font(), show=show)
        self._win = self.create_window(10, palette["field_h"] / 2, anchor="w",
                                       window=self.inner)
        # 选完值松手后，Combobox 会把整段文字保持选中状态，压着蓝底/白底看着像白块
        self.inner.bind("<<ComboboxSelected>>",
                        lambda _e: self.inner.selection_clear(), add="+")
        self.inner.bind("<FocusOut>",
                        lambda _e: self.inner.selection_clear(), add="+")
        self.bind("<Configure>", self._on_configure)
        self.inner.bind("<Configure>", lambda e: None)

    def _on_configure(self, _event=None) -> None:
        w = self.winfo_width()
        h = self._px(self.winfo_height(), self.pal["field_h"])
        self.coords(self._win, 11, h / 2)
        self.itemconfigure(self._win, width=max(20, w - 22))
        self._draw()

    def _draw(self) -> None:
        self.delete("bgshape")
        w = self._px(self.winfo_width(), 120)
        h = self._px(self.winfo_height(), self.pal["field_h"])
        self.create_polygon(_round_points(1, 1, w - 1, h - 1, self.pal["radius"]),
                            fill=self.pal["field"], outline=self.pal["border"],
                            width=1, smooth=True, tags="bgshape")
        self.tag_lower("bgshape")

    def configure(self, **kw):
        if "show" in kw:
            self.inner.configure(show=kw.pop("show"))
        if "state" in kw:
            self.inner.configure(state=kw.pop("state"))
        if "textvariable" in kw:
            self.var = kw.pop("textvariable")
            self.inner.configure(textvariable=self.var)
        if kw:
            tk.Canvas.configure(self, **kw)

    config = configure

    def cget(self, key):
        if key == "textvariable":
            return self.var
        if key == "state":
            return self.inner.cget("state")
        if key == "show":
            return self.inner.cget("show")
        return tk.Canvas.cget(self, key)

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
        self.configure(bg=self.pal["bg"])
        self.inner.configure(bg=self.pal["field"], fg=self.pal["field_fg"],
                             insertbackground=self.pal["field_fg"],
                             font=self._font())
        self._draw()


class RoundCombo(tk.Canvas, _Painted):
    """圆角下拉框：内嵌一个无边框 ttk.Combobox，边框自己画。"""

    def __init__(self, parent, values, textvariable=None, palette: dict = None,
                 state: str = "readonly", width: int = 180) -> None:
        tk.Canvas.__init__(self, parent, highlightthickness=0, bd=0,
                           bg=palette["bg"], height=palette["field_h"],
                           width=width)
        _Painted.__init__(self, palette)
        self.var = textvariable
        self.inner = ttk.Combobox(self, values=values, textvariable=textvariable,
                                  state=state, font=self._font(),
                                  style="Round.TCombobox")
        self._win = self.create_window(10, palette["field_h"] / 2, anchor="w",
                                       window=self.inner)
        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, _event=None) -> None:
        w = self.winfo_width()
        h = self._px(self.winfo_height(), self.pal["field_h"])
        self.coords(self._win, 8, h / 2)
        # 高度也钉死，否则 Combobox 的请求高度更大，会在圆角外面露出白底
        self.itemconfigure(self._win, width=max(40, w - 10),
                           height=max(22, h - 8))
        self._draw()

    def _draw(self) -> None:
        w = self._px(self.winfo_width(), 180)
        h = self._px(self.winfo_height(), self.pal["field_h"])
        self.create_polygon(_round_points(1, 1, w - 1, h - 1, self.pal["radius"]),
                            fill=self.pal["field"], outline=self.pal["border"],
                            width=1, smooth=True, tags="bgshape")
        self.tag_lower("bgshape")

    def configure(self, **kw):
        if "values" in kw:
            self.inner.configure(values=kw.pop("values"))
        if "state" in kw:
            self.inner.configure(state=kw.pop("state"))
        if "textvariable" in kw:
            self.var = kw.pop("textvariable")
            self.inner.configure(textvariable=self.var)
        if kw:
            tk.Canvas.configure(self, **kw)

    config = configure

    def cget(self, key):
        if key in ("values", "state", "textvariable"):
            return self.inner.cget(key)
        return tk.Canvas.cget(self, key)

    def get(self):
        return self.inner.get()

    def set(self, value):
        self.inner.set(value)

    def current(self, index=None):
        return self.inner.current(index)

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
        self.configure(bg=self.pal["bg"])
        # 换字体/换主题后必须把 style 重新指定一遍，否则内部 Entry 会退回默认白底
        self.inner.configure(style="Round.TCombobox", font=self._font())
        self._draw()


class RoundSpin(tk.Canvas, _Painted):
    """圆角数字框：内嵌 ttk.Spinbox。"""

    def __init__(self, parent, textvariable=None, palette: dict = None,
                 from_: float = 1, to: float = 99, width: int = 84,
                 increment: float = 1, command=None) -> None:
        tk.Canvas.__init__(self, parent, highlightthickness=0, bd=0,
                           bg=palette["bg"], height=palette["field_h"],
                           width=width)
        _Painted.__init__(self, palette)
        self.var = textvariable
        self.command = command
        self.inner = ttk.Spinbox(self, from_=from_, to=to, increment=increment,
                                 textvariable=textvariable, font=self._font(),
                                 style="Round.TSpinbox", width=2,
                                 command=self._on_spin)
        self._win = self.create_window(10, palette["field_h"] / 2, anchor="w",
                                       window=self.inner)
        self.bind("<Configure>", self._on_configure)
        if textvariable is not None:
            textvariable.trace_add("write", lambda *_a: self._on_spin())

    def _on_spin(self) -> None:
        if callable(self.command):
            try:
                self.command()
            except Exception:  # noqa: BLE001
                pass

    def _on_configure(self, _event=None) -> None:
        w = self.winfo_width()
        h = self._px(self.winfo_height(), self.pal["field_h"])
        self.coords(self._win, 6, h / 2)
        self.itemconfigure(self._win, width=max(34, w - 10))
        self._draw()

    def _draw(self) -> None:
        w = self._px(self.winfo_width(), 84)
        h = self._px(self.winfo_height(), self.pal["field_h"])
        self.create_polygon(_round_points(1, 1, w - 1, h - 1, self.pal["radius"]),
                            fill=self.pal["field"], outline=self.pal["border"],
                            width=1, smooth=True, tags="bgshape")
        self.tag_lower("bgshape")

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
        self.configure(bg=self.pal["bg"])
        self.inner.configure(font=self._font())
        self._draw()


class RoundCheck(tk.Frame):
    """复选框：小方块仍自己画，文字交给 tk.Label。

    以前文字是 Canvas 画的，宽度要自己估；Tk 给的 font.measure() 只是逻辑宽度，
    高 DPI 下实际字形更宽，估小一点点就变成「字缺一角」。现在文字由 Label 承载，
    宽度是 Tk 自己按渲染结果算的，从根上就不可能再裁字。
    """

    def __init__(self, parent, text: str = "", variable=None, command=None,
                 palette: dict = None) -> None:
        pal = dict(palette or {})
        tk.Frame.__init__(self, parent, bg=pal.get("bg", "white"), cursor="hand2")
        self.pal = pal
        self.text = text
        self.var = variable or tk.BooleanVar(value=False)
        self.command = command
        self._box = tk.Canvas(self, width=16, height=16, bd=0, highlightthickness=0,
                              bg=pal.get("bg", "white"), cursor="hand2")
        self._box.pack(side="left", padx=(0, 8), pady=2)
        self._label = tk.Label(self, text=text, anchor="w", bd=0,
                               bg=pal.get("bg", "white"), fg=pal.get("fg", "black"),
                               cursor="hand2",
                               font=(pal.get("font_family", "Microsoft YaHei UI"),
                                     int(pal.get("font_size", 10))))
        self._label.pack(side="left")
        for widget in (self, self._box, self._label):
            widget.bind("<Button-1>", self._toggle)
        self.var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _toggle(self, _event=None) -> None:
        self.var.set(not bool(self.var.get()))
        if self.command:
            self.command()

    def _draw(self) -> None:
        canvas = self._box
        canvas.delete("all")
        checked = bool(self.var.get())
        fill = self.pal.get("accent") if checked else self.pal.get("field")
        outline = self.pal.get("accent") if checked else self.pal.get("border_strong")
        canvas.create_polygon(_round_points(1, 1, 15, 15, 4), fill=fill,
                              outline=outline, width=1, smooth=True)
        if checked:
            canvas.create_line(4.5, 8, 7, 11, 12, 4.5,
                               fill=self.pal.get("accent_text", "white"), width=2,
                               capstyle="round", joinstyle="round")

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = dict(palette)
        bg = self.pal["bg"]
        self.configure(bg=bg)
        self._box.configure(bg=bg)
        self._label.configure(bg=bg, fg=self.pal["fg"],
                              font=(self.pal.get("font_family", "Microsoft YaHei UI"),
                                    int(self.pal.get("font_size", 10))))
        self._draw()

    # 兼容老调用点
    def configure(self, **kw):
        if "text" in kw:
            self.text = kw.pop("text")
            self._label.configure(text=self.text)
        if kw:
            tk.Frame.configure(self, **kw)

    config = configure

    def cget(self, key):
        if key == "text":
            return self.text
        return tk.Frame.cget(self, key)


class RoundProgress(tk.Canvas, _Painted):
    """圆角进度条（替代 ttk.Progressbar，接口保持 configure(value=...)/cget）。"""

    def __init__(self, parent, palette: dict = None, height: int = 14) -> None:
        tk.Canvas.__init__(self, parent, highlightthickness=0, bd=0,
                           bg=palette["bg"], height=height)
        _Painted.__init__(self, palette)
        self._value = 0
        self.bind("<Configure>", self._throttled_draw)

    def configure(self, **kw):
        if "value" in kw:
            self._value = max(0, min(100, float(kw.pop("value") or 0)))
            self._draw()
        if kw:
            tk.Canvas.configure(self, **kw)

    config = configure

    def cget(self, key):
        if key == "value":
            return self._value
        return tk.Canvas.cget(self, key)

    def _draw(self) -> None:
        self.delete("all")
        w = self._px(self.winfo_width(), 100)
        h = self._px(self.winfo_height(), 14)
        r = h / 2
        self.create_polygon(_round_points(1, 1, w - 1, h - 1, r),
                            fill=self.pal["btn_bg"], outline=self.pal["border"],
                            width=1, smooth=True)
        if self._value > 0:
            span = max(h, (w - 2) * self._value / 100.0)
            self.create_polygon(_round_points(1, 1, 1 + span, h - 1, r),
                                fill=self.pal["accent"], outline="", smooth=True)

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
        self.configure(bg=self.pal["bg"])
        self._draw()


class RoundPanel(tk.Canvas, _Painted):
    """圆角卡片：外圈自己画，真正的内容放进 inner 里。用来装日志区之类的大块。"""

    def __init__(self, parent, palette: dict = None, padding: int = 8,
                 height: int = 160) -> None:
        tk.Canvas.__init__(self, parent, highlightthickness=0, bd=0,
                           bg=palette["bg"], height=height)
        _Painted.__init__(self, palette)
        self.padding = padding
        self.inner = tk.Frame(self, bg=palette["card"])
        self._win = self.create_window(padding, padding, anchor="nw",
                                       window=self.inner)
        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, _event=None) -> None:
        w = self.winfo_width()
        h = self._px(self.winfo_height(), 160)
        pad = self.padding
        self.coords(self._win, pad, pad)
        self.itemconfigure(self._win, width=max(10, w - pad * 2),
                           height=max(10, h - pad * 2))
        self._draw()

    def _draw(self) -> None:
        self.delete("bgshape")
        w = self._px(self.winfo_width(), 200)
        h = self._px(self.winfo_height(), 160)
        self.create_polygon(_round_points(1, 1, w - 1, h - 1, self.pal["radius"]),
                            fill=self.pal["card"], outline=self.pal["border"],
                            width=1, smooth=True, tags="bgshape")
        self.tag_lower("bgshape")

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
        self.configure(bg=self.pal["bg"])
        self.inner.configure(bg=self.pal["card"])
        self._draw()


class TemplateHeader(tk.Canvas, _Painted):
    """顶部那条：「◆ 当前模式：隐写_」+ 一条细横线。"""

    _CARET_MS = 520          # 下划线闪一下的间隔（硬切，不做渐变）

    def __init__(self, master, palette: dict, mode: str = "隐写",
                 brand: str = "") -> None:
        tk.Canvas.__init__(self, master, highlightthickness=0, bd=0,
                           bg=palette["bg"], height=68)
        _Painted.__init__(self, palette)
        self.mode = mode
        self.brand = brand or APP_NAME
        self._caret_item = None
        self._caret_on = True
        self._blink_job = None
        self.bind("<Configure>", self._throttled_draw)
        self._draw()

    def _blink(self) -> None:
        """光标硬切：显 -> 隐 -> 显 ……"""
        self._blink_job = None
        if not self.winfo_exists():
            return
        self._caret_on = not self._caret_on
        try:
            self.itemconfigure(self._caret_item,
                               state="normal" if self._caret_on else "hidden")
        except tk.TclError:
            return
        self._blink_job = self.after(self._CARET_MS, self._blink)

    def destroy(self) -> None:
        if self._blink_job is not None:
            try:
                self.after_cancel(self._blink_job)
            except tk.TclError:
                pass
            self._blink_job = None
        tk.Canvas.destroy(self)

    def _tfont(self, delta: int = 0, bold: bool = False) -> tuple:
        family = self.pal.get("font_family", "Microsoft YaHei UI")
        size = max(6, self.pal.get("font_size", 10) + delta)
        return (family, size, "bold") if bold else (family, size)

    def _text_w(self, text: str) -> int:
        # 标题的实际宽度（按真正用的字号量，不带 _TEXT_SCALE 的余量）
        font = _tk_font(self.pal.get("font_family", "Microsoft YaHei UI"),
                        max(6, self.pal.get("font_size", 10) + 3), bold=True)
        return int(font.measure(text or ""))

    def set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self._draw()

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
            try:
                self.configure(bg=palette["bg"])
            except tk.TclError:
                pass
        self.configure(height=max(58, int(self.pal["font_size"] * 4.2)))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        pal = self.pal
        w = self._px(self.winfo_width(), 900)
        h = self._px(self.winfo_height(), 68)
        cy = h / 2 - 1
        size = min(h / 2 - 6, 17.0)              # 只留一个菱形，画大一点
        x = 18 + size
        self.create_polygon(x, cy - size, x + size, cy, x, cy + size, x - size, cy,
                            fill=pal["accent"], outline="")
        label = "当前模式：" + self.mode
        lx = x + size + 14
        self.create_text(lx, cy, text=label, anchor="w",
                         fill=pal["fg"], font=self._tfont(3, bold=True))
        # 光标画成一小段粗横线，紧贴文字右下角、略低于基线（照参考图）
        cx = lx + self._text_w(label) + 7
        # 放到文字右下方（字的底边再往下一点），不要跟字齐平
        cy2 = cy + max(8, int(self.pal["font_size"] * 0.95)) + 7
        self._caret_item = self.create_line(cx, cy2, cx + 16, cy2,
                                            fill=pal["accent"], width=3,
                                            capstyle="round")
        if not self._caret_on:
            self.itemconfigure(self._caret_item, state="hidden")
        if self._blink_job is None:
            self._blink_job = self.after(self._CARET_MS, self._blink)
        self.create_line(0, h - 1, w, h - 1, fill=pal["border"])


class _TabHead(tk.Canvas, _Painted):
    """一个页签头（自绘）。"""

    def __init__(self, parent, text: str, palette: dict, on_click) -> None:
        tk.Canvas.__init__(self, parent, highlightthickness=0, bd=0,
                           bg=palette["bg"], height=self._min_height(palette))
        _Painted.__init__(self, palette)
        self.text = text
        self.on_click = on_click
        self.active = False
        self._hover = False
        self.configure(width=self._calc_width())
        self.bind("<Configure>", self._throttled_draw)   # 尺寸定下来后重画一次
        self.bind("<Button-1>", lambda e: self.on_click())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    @staticmethod
    def _min_height(palette: dict) -> int:
        """页签头高度跟着字号走，字号调大了也不会把文字切掉。"""
        return max(34, int(palette["font_size"] * 1.9) + 12)

    def _enter(self, _e) -> None:
        self._hover = True
        self.configure(cursor="hand2")
        self._draw()

    def _leave(self, _e) -> None:
        self._hover = False
        self._draw()

    def set_text(self, text: str) -> None:
        self.text = text
        self.configure(width=self._calc_width())
        self._draw()

    def _calc_width(self) -> int:
        return max(84, self._measure(self.text) + 40)

    def _fit_delta(self, avail: int) -> int:
        """按分到的宽度挑一个放得下的字号：字多了自动缩一号，不会被切掉。"""
        for delta in (0, -1, -2, -3, -4):
            if self._measure(self.text, delta) + 20 <= avail:
                return delta
        return -4

    def _draw(self) -> None:
        self.delete("all")
        pal = self.pal
        w = self._px(self.winfo_width(), self._calc_width())
        h = self._px(self.winfo_height(), self._min_height(pal))
        if self.active:
            fill, fg = pal["card"], pal["accent"]
            outline = pal["border"]
        elif self._hover:
            fill, fg = _mix(pal["btn_bg"], pal["accent"], 0.18), pal["fg"]
            outline = pal["border"]
        else:
            fill, fg = pal["btn_bg"], pal["muted"]
            outline = pal["border"]
        self.create_polygon(_round_points(1, 1, w - 1, h - 2, pal["radius"]),
                            fill=fill, outline=outline, width=1, smooth=True)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg,
                         font=self._font(self._fit_delta(w)))

    def refresh(self, palette: Optional[dict] = None) -> None:
        if palette is not None:
            self.pal = palette
        self.configure(bg=self.pal["bg"])
        self.configure(height=self._min_height(self.pal))   # 字号变了高度也要跟着变
        self.configure(width=self._calc_width())
        self._draw()


# ------------------------------------------------------------ 模式图标



MODE_MASK_B64 = {
    "stego": "eNqVVg1QlVUafs/5vu9eFNEbJgirrlCJIYk/EOsgGBMxgqmFVE5QYcGga6ZOmpmZ24+5kblG/38YmpEZo+vuCk1DGmiatjVNI2iKUhoJIugFES6X79lzzv35Lq2zumeYy/nOOe95f57nfd9DdMXBmOe/pjH6P4Y4nP1RTUXBcDHX+bWLGUY55OgoyzCI+LUpZZpGz6Exb1zW5g6gbvVYZe9VpXTxM8PZeYv8iJi/T2jdfb/javZycW/wgweBHWTjSknC+tPA2ZIp/ytImrgycsUJoBszlV6mi5MhOTvdwKHFo66slMnb4ja2A/96rPt0kA8JLuVvWvEDcPmTOwd4r/qdW2nbAFfZVFqItaT7t9SM3/ZeG3DihfFy3s+toLlfAc1/HUNkO2nGWpuMhtw8WCI67OEvRZCq5zl8e9L/sCX1wJHFYUJKS0ONJcbp4bP4JZsMGaT4tQ1A43S1K92KKW4B9txrlwdttBn5fjM5JQDfonsUceXZwJk70DORaVI0eUsvzPJp8lho/FAa1nEhlBj3aNRoFpbTp+a96iYVpLXYJSM/8wugbcM4yS7KbUZrdi4+8MTba2u04+56pJDmpSAf2NYxWErjp+UR0klO0W7zAC43YhrjFHmjorcwb2QdsFPjFuUbEEH3wVkw0IO4TrnuUnoLqNeZ9lo3aqKYXOUV2LPARszvcExvo42+xzwflBqlYDc/bJqriJah/SdUSzlOia/aFcCaOqbTGqwnva/DYZnAlqfeCrMnimhp03hq6gsjEZ05rxAZfnWM2U4gnjRXVwQFEifZbe6WAdHDCzpbB0kabcEExhldt6Z8ZbAkYzq+Fgf2YkEgpTT2b8wRJrEZgqeLhemMBt8itYSIHMEemwBiKwqFxF2oNyx9nEZ1ng2WxrRh62zLEF2g+N09PyCdKLzTOUxs6N9htqVQpyewQfwyyn/Gh58MDqPr142kj3Af0XyUKSjnYa/nANd1zrQ6TJTMW7JM2Nw/zx76Bp1/IDqINCnHBjWZSYJuXtkUHGKMGXo9hrDAcOmsEDg6nSgJDYYHjmfwsfJ/9KKFf6RSb5iGx3FmJZmmGVrmN3faBecnNy1UZnIW2dEdzQw2RaRl64xzXeFiOWuu7b8S2zcG+WoKvYNistM/sWSmqxufCpPsnfh1Y6K/+sUmJSQmJt6amJSYFCfs8lVyFuduDWW0D+PpHDBdqOHTd5nAvqIIT/65YY1UK/ac/iEQpoITNyyDedLOVDzGrPwRcH6YLHKrCEcrqyrFqKo8gmWWnEa347idURDtAF6Q68oS4/bSC8BQRuvNfN/ROeY7AeTi/DByyOAsH66xgsKLjr00WW2Ez18q8rcSqSKcKqYJqA0gs0552C9LQAaqZWVbLvyoLYr07Z7qG+EBV5Cmu2WAJcjYwEZMFdhsR67i2NjVorY5yzJ0JtRFun/WfWdZHW4MqJ6SlduFplNulVPiz8goc4pWNFwENxmf++slVSCD6QHNNeyCK4a0Bne45q9aEUUHTo/U7ZSPv/lioYv29igZup8QGpVgI1E5VnqbDvP3O/sbKLDk5mJLMHlrriJbjKs9nIka8WyUr+mICuGY/fKXZ1xI1+26GjZ9Cvpa9pfkhFkYfiaqKz3igqvi7mDFTRZcLBiLnr6ukIC0aDc7ZPve6PDJTcWpARrFv9EM/PzSJOn0drTtfDzlT65Lm973jw8umsmJC8qbsc+HPduP+wUUFJpXJS6sKQiytbhfCRJNqAf9Ru9o0UFe7IUfihwc4lz2M4pdcxTIFk0QzsrVs4oKs7PS06alpk5LS8/MLvzzrKcrBUSr/FDYj6sCwGQ1NTJXDSWaWn5eajh/7EBVxdaysq0VVQeOtcqV9m2pAdgvxt89vUPBp3JvSMqi92pPOi0rL52s3bT0ttCAlstYaGvvOOZtOrrwjFJneLaMoNDYiQkJE2Kjg8hqtJbCYrxpKdRni/iM0OmmdXsPfpjpPZO1+XBtcUxAKqmIRnc7w4V3MjaOou+B44/ZKLtd2fdZsGEYA7ap+cUc6vcY0ehj/EUtRT17BtifJ9rbBBdeSxiT14B3RQV6E6ceGDO5BL2TWGBp1dgkXMq1sYR3u4CKdNXpK/C83Ir6DXF0s9l8g/xY44ufpXCFIMsxAdvr8aQACblwMUTTuZ1exOrrVsqyx3UtuL3D0a+FCRuza7rcR54a4XnQcBqJOk+Xmmf2dPWYhSrL6EeM7u+h/BoazjxdW+bvoDangxtC3wa0/tqKEqHP4MKIwfS7kqzyyv920+gTvCwnY8/1TbCNd5+PlR/rRG3QrvCwDuiGLLYLpanxRWfwqgBtA5rmx6e8j8tx7CpPZ06ZLQqzTYbGNb1Uzc9l0VVf3KKcrdhV/fYd3s873qre9WQkXcNDXfNZ7G28/rX/ADu97RM=",
    "unstego": "eNqdlltMFGcUxwfXclNYBNcY3VJIXxpvWNJotFGjhDWItUErYJ98sE284VP7UBCeANHE21Mj2ia1ogh4hcaWdNN6AS3ilWQBlYq7LMtiokR2YL//wfSbcVl3doaZSb+HzTln5rfzXf7nfEcQNMasnNLGBz5RHLzf8ENOimB6/C8uufCcm4ggD264zxYmG1MfVXtIfn+Sk37cVekGE6x6Lb8q9jjrf+Kj3tkryvCrSr3pbv1X+veeY1+kWyZDlvRNx3ulj/ZtmYpKOCFRzflx0Q/iNrZI5I8JmljGP4zo7zXa/7n2OhG7o7XKJW7GxJKp17BPZKx/kSq82A/0ZOvt2We9wNDCqGC6B2iz6W/2nNuA267ckk6gPclQEXeAjvjIyCngSZqxKGzPgBMR/mZ+0kvMaHDpGPBl2LMOgHabE28JwR1W6wHgltlUaQcqQ6Z9FLTCLPc54c28d2YN8Jv53PwdqJKNpCGQw+gEWq5aQ2YewTdTMoqApx8YcC0Mh0JmbB/wlWQ0AEcMsOOMvfx40jkG1AtCSooPyNPH9vIkWhv2NgLe5OTcXII4TxfL49iO9659DLRuXXk5kWuaHrZgBKiJ8C09RKWlFy8StepQMWlPgCZF6E+ixsbHj4G697Fvv4niLE7gXqIidA54+HB4OFLi24PBaiV3kmEwqjzw5PH5xscjuYJgkB2NfOd7xoLRGuScKCo5YScULk8wfC1occp58plOgP0SE/POyQ4wViFocENDXV3AmchoETHWMF02574A+1W9xfK+XLpE9IcivCnIWLNUYuPbeK2KVXP8HJqaKipU5+7gs3PabLbTQP9cNSade1mZw0EIROls9QiR1+udmAh8qqGE+VxnOTmaul42TDTxFijQUlA+MGjl2dgIHI5+luUFGPtOU3lH5TwShGJeO1V5+8lzsFpNLJbX0K1yDfCDclWPM9tPWzS59ZN1QjgItJivS9eAkIQ/DICWm8VW8jo4P2TzD94wy7WFP8drjBe0yxy2h+Cxhr0tQGCRGSxrTHmoP/PLNtUYm81rxknFvXmfXy0zjbAkfql0xivbJC6Qm7MNbk2+J57oliKL569rqR6W3Q34F6uXzDuDUZ3bcy/PLrfWpZx5lzdizlXa1Oq/eN/TkaH5bMYpqc+6nKdK8dgNV6Q+qzZxqrkU9Uuk6/AGe7gCTLPnH+mWqOeFOmtPqxmR+8hRV2tdLR91ra6A3EeOVBscb+bBAXXfOnAgw1gUKdvOD0T2yZ76YqtJ0ac6yi888o+P+x9d2J+baj43TXD/AR9Uap0=",
    "hash": "eNrt1jFIW0EYAODfoEJSqqbpVpBCTUQRdCldhC6BtiCKCg4dnLs0hRDaUlcXdWuaJRChS0pTheLQxSGUUhSH10KhUAVDXgoahEwSkv/uXnz3vxBjGuvdm7T0n96R+3j//X94/wEox73knmmamQnQCm+iyjlnQoiNfg3W9xV53eHvIXW2jacOd68rM8bYqcNFDcYYVj++O0Jb8qJfg7GDuwC3vknHp3TYiFyFyb1QY/ZeViQGtxWdZJZlidIdZz0ny3OxqzNLVJ7ROlggF1Y5m0XBnkuWp3bse1VKUnfsJYTy1A98qlbJY8pUiOVfTh8/dyqxw6Go/W+hOnK5NgIdqn171eSMmxrtXmg4LQawQvXXZoM/XLGgyVyxvLO+3My8Ckn+Z/9y33rdna1ny83bOnxf0E2Snk+ILhi8RnK6bML55h/qlQSu5eSnCktjegxidFPA+3pJgq9AEy2qyWCGXmc4EyakzCBNbpqehwvKzJuTG3Pd8nm8qMxglHYmPQCdsQoqM3hM42IKbswbXGks1mORy4EYTx/QeOOIOwGlK9sa57VajTu3Pdtt9jb9+CiRSq3+EalU4iF8F6Lh7CTfNN8UnlSrrG0gRhpOxs/JM7m8Pd99sJ2c96QiLbcg6XibkC7juGMj/qCr9ex/c/732Wx2aXag7bdqvdzelTP+E2NE1gw=",
    "poly": "eNqVVn1MlWUUP+/zvBfwgwTzA4UZZAbZ3EzAYbX8SPmjJi2g+VHpStxa6jI1v9K56RDd+kdLNHOWS5EMFTZAW+ICBWfWhuLHsETQpgiYoMS9cO99f53nfbmX9/Ih+uzu3X2f9/yec37nnOecQ9Tb0nSiebduzSfSNXripVAJheBVmPgUSEkUle2FF/zz7o4yN/pfQlDIqnqgAxXl/ED9FyFqrz8T+ey0i0Czy+OKiebHA+BSOqvU+iOWWMS8dmc6sZLoczgzs/m1ePJjabKuyF0uoGLGsHs4TVJSCe4Nm1EBtGf3TdNH7EaGpDK0xGhCaNHNKCOx6EbfNH3EWjLDiVYDi4ht1uljYDVReGZL7zT9xHLi+OMEJ/IVTAGPwzmBj4zLUTS7R1MRy2ZiZ2fyB12/gIYIyyYhRt7DBd4imnm2O80uYhpJodNmIN33VVIasIV0IUnrRpOfaZcsYkxSUpIHBywrLUt/gGcKbzM1P00F1CjxBNueG2daoMkBV1EXJvwsNDGkFtcGKIcomrksejKRQZIWeOGuiCcKFubxO4Fke6gkzQR2mgaIYKL4cje8C0kqj7UblctjFYhZJPuEqMvSHeZRyucUu7zSaMdx9h4dMh6x8kd5KXyaCKvD9dAgh25bjqDB1cp0tiglzxQ1chTuR+Ql7W/g98sbx9EBNMf1TIrYB+yqcRsvs1DD/qSfccjCHSEatfQcb7aVGsbplDnp3daclBLDKG1jgXNLRxH95MfJID506r5GPHY17pvKYkGyC9dJevgpdweamhp7rKYmdLhLhisncYjtON5yOCJZobE+bMTQbmtE2DpW1xSpO8y4dMNJOoTaUvwzuKdfBt3GmVqWlr3gJE324LPRHcgihxawHJQJd9QyeCZbct1xp42aUNqDh89pAfdTaGMe4jsKvWGc7gUnKQX4gMSoB/g+sCJI2o/mSEHvA++YggH+FEGXjd8F36INcL8SmJ8TO7CJc1CcN64EiW7+1OlTYIbCD67DiUBcMW4/o+SnG1hCegBOF+F3UKDEzZJiuxCSZgGLVaZLysfdcOGw44IpC66XVW3ShF5p/Cn9nhHyD+OSQ91HoY13YRuL2nAi5hGyLSWS3gIW+q6STh8Cs31fdqE1Rthx/Pg3otP9kn41bg6ybrwmBtYYJZ1WC23kfRy05fVRbYoH63wqJCW4sdZXB9d0htt6W8u1Rsvz4fKo1KgZ5K8pkrfuj1TahTaiCTl+J7H2G0Yp+e/ft9NUyPWuBIlp5WJh5sYO/De2K32kCv60PRbuII6Vq5DbQ7YdzljVH15sw1f2YKrgVxyFWScOo81QIbdVfTG0no3nfnQEDcMCT5wOow25Fq4dRYEpqdNyeF8jetWLFYHFTVIhi3fi3K0vsAWSa5eUQtOUwpBq4wxRmfHXAOUuTRPS/My6x7a6LdwhA/kRQzS7mTJEzgfenM7uEiF6QPMaEnEcVh08Ble7q/5a6ZGvv8yYnTRuWLAl8ItRdck4Zf13DH0+8e2P1u3I/e1qvbPdpeou13kPjK6i5b7/9/mi/Vkr5mxQc8j61GWb9xZUVDe2d0kY8C5gnholFHNncxZ+U3yxttlrq3uGYTsPLbeqTmYXOfmAEwmkWX0stQq4uSaYBo6Oe/3dTzZlHy27csephDsaqsvz925Zkv7G+KhBFLL6JlCVZvUxq2+u5EJfu9gW4LAx7wHzYp61RSGDUY2r7OOBfwBJ5ubBTcX0YBwQaw4M3FrYV8nlgGtXZOA44p/kDr9kfdCkmARMEuYJvrmgKKHn+KPuemol09861PwvaCIwUTFRDXorN+iLab2PWybNu0DNYjUe+HBqIMioAe6u7Hu889Esn8VtR1M4LcgaQHoQ62NgVTQTAOYTd7gPYr3TfLgtNBqIDs1SxFL7myPtNK9v93i2Vz+eWC8021Weqckq8gnn5E6a8QUqzwrin36in1tXN7dv1P+pwYQr",
    "ui": "eNpjYBgJgJ9owMcH18SScfAOCeBIKS9YG8+2X7euXr16/Rqx4PM5VQYGZuZ1R7X5uLjYWFhYgCQrKyuMxAG4eRRWX+DlDQ39ZUtqaEi/Lytbu/aTCqn6eB9cuXL06Edl0vX9+gXX51cHIgOqQGRoOQF9f/8eOwbV51YAIr1yQaRnOl59fA/B+uRJdSfXA/L1Af1Hpr5PxkJCQsKCwLQnDCMFBASE8QCFxyB9f589fPjwEdEAqPjxn///jx79c+3cuXMXsILz589f/PX7CpBCEbv0E6TvowYbHsD17I0cupjII3C4KOELA6anb8TQxXgg8UdvfXjTNcvTNxI40tmoPuz65PAm/ieDRd8nG2lpaVlcQPEFLn1/P3/48OEjTvAPp77H9/GBP6PpbFQfZfpQ6k2c+eE1P6a+z5+XLv2iQrq+kyft7H55kKpP82tGBgPD5NveGhrquIDWy/fWKAIaGtbHtrOwAFtMU3/9+v2HaPD71681AhB77eceOnbsOHHg2LFlPgyjACcAAMl1YmY=",
    "help": "eNqVln9olVUYx5/z497LFtsUqZZzOueypYEVUlvSD1PwD3UVBckykMCZP1qp9GOkTRYLIigEYxW5ykGBaFBEUVSUmxrJ1hTW1nKbPyKhDHVjuz/e9z1Pzznv/fHed/fdvR7Y7r0v7+d8n/N9nvOcA1DIYJInv6W/FDL0u+X3P/l0w7IiAMEKxQSIxu/GUY9zHXe50xSErfiVkEQ0GrMRrQMlhYESmmy04kYOVUxh/8JCQAFNqBKIlw7ve+ntYw7aCRydy3h+rM6xLby2a7b5uewwOgnsESJfAnjoDCZw7A6aQUqdhN1acUf+xTViwrl2O4Rd97mENkyov0qZmDEfHH5ScXweQpkKYL9RAJtmrgEOc6cUXirmzBPBRoyrL8Wja2iuIFEBqzGOXSC8U90yiXjhKOLvexYFiUrY5ESdFiY9TgEfQorddhCnjqwL5xSV8AxO4VaQWU/70XH6leNYGCTKWPkADlUy5tWLXECc2IykhzErQJTBDfUl4H3E2RIKcaDsb1TkK9qx3KIs+ZceIXgdY/g+7Kf/nVv606LrfaIsOwAJFVeUgw/CncrG88BWHbqaFB3cUxNkL1UdRH6mzHRTYZ+kz0Z6OG9nX0r06Poc9rrCC35EKvMVxukYfg8hSi17OI9oeGnrZV3W7bpZzLqMjlVLPsmZRBkree/UWfI+YWOnxiR0YBTfNKkVwaISWs12p07RDrpcBSwnZy4Wu7lNivZmiXIz/SE7rlPdswrcKufwCznzRLqWXNFP0qJ7a9x9d5D23en9KyFV5BI2kzPfenqNEa3IXmkIOqk87oY0RtUw+z9qGouzmlRGFHX1DiznhquXYe8m+4CcafcVvRGt3N09qZQdp0TBR8TVeXeigHuQaqaI+beRiADUnXOUE8fPc3Dkzyl69phPUL9S+aGDigL9oUqYOLM5Cc+SM1/7ujCHyK5/zfLOboSkL9kcgzlX0InX+MCG04iUsom2UqoWNw/3ZnH04yA50+YNlMtOSqBC/GyxiVjnPUr17OPqyZmxSMYZAfdR51GJ7jWEMLOW1ygf/hOFsV6KviHTtzjUOjTGb0s1aqrrjmMb/AeRhO3kzFfJKJiUtC+b0Kbs1Ga57M8UgxuvKhWrzszHBZmswVtTIMvBkdDH5EyrfodxsW3fzXT8aNDC8zUuyOCRlqppIJ3FlKmRMDkj4C3E4QUa3JoEhX7hKTrd50yrKcb7yZm1dOFgS61EDP804DYDLiJKQhdOoC9/xplmcuYLvRG+oQxYXnCMQA6rY9hTPF0PbhpXKloFsNak28Lh+RrcngIZLFlXNN0YCqCLnNnLigapbfTpanbBHQasDrzuCHiAREbhBSrDf4qb9dvDlWlwdCGFmhtl4gwVW9NFunQ0mePfwj8M+FwS5EFXgJ1oKUVsnxAheDEDNlODxZHKgEsLh/IJOptodQ8Z311wHtAcWxza8gf8+zqzwk9phTYeMUlKgkMVEIZ23SreCOZWoqPsqWqW7NAva3CwAt7RcR4v40EXFiYGnUl9aKQWbMDed/VRcqIU2Aw3P8SRkvS8GrSot5PaibKZ7oAMNrw6H7x3nFfQsu182PS9KaEFqeuezIsJ31GpQTw+CwRc56CN+XgEOFz34LnaA8D/4wUJbg==",
}
MODE_MASK_SIDE = 56
MODE_ORDER = ("stego", "unstego", "hash", "poly", "ui", "help")


_MASK_CACHE: dict = {}
_ORB_CACHE: dict = {}
_ICON_CACHE: dict = {}




def _mode_mask(kind: str) -> bytes:
    """取出某个模式图标的 alpha 蒙版（SIDE×SIDE，0-255）。"""
    mask = _MASK_CACHE.get(kind)
    if mask is not None:
        return mask
    data = MODE_MASK_B64.get(kind)
    if not data:
        mask = bytes(MODE_MASK_SIDE * MODE_MASK_SIDE)
    else:
        try:
            mask = zlib.decompress(base64.b64decode(data))
        except (ValueError, zlib.error):
            mask = bytes(MODE_MASK_SIDE * MODE_MASK_SIDE)
    _MASK_CACHE[kind] = mask
    return mask


def _hex_rgb(color: str) -> tuple:
    color = color.lstrip("#")
    if len(color) == 3:
        color = "".join(c * 2 for c in color)
    try:
        return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))
    except (ValueError, IndexError):
        return (128, 128, 128)


def _png_bytes(width: int, height: int, rgba: bytes) -> bytes:
    """把 RGBA 原始像素编成 PNG（纯标准库，走 zlib）。"""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)                       # filter: none
        raw += rgba[y * stride:(y + 1) * stride]
    head = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", head) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 6)) +
            chunk(b"IEND", b""))





# pen-line.svg 的 path，贝塞尔已采样成折线，坐标归一化到 -1..1
PEN_STROKES = (
    ((0.292, -0.542), (0.527, -0.306)),
    ((0.083, 0.750), (0.750, 0.750)),
    ((-0.750, 0.750), (-0.746, 0.722), (-0.743, 0.699), (-0.740, 0.677), (-0.737, 0.657), (-0.734, 0.639), (-0.731, 0.622), (-0.728, 0.606), (-0.726, 0.592), (-0.723, 0.578), (-0.720, 0.565), (-0.716, 0.553), (-0.713, 0.541), (-0.709, 0.530), (-0.706, 0.520), (-0.702, 0.510), (-0.698, 0.500), (-0.693, 0.490), (-0.689, 0.480), (-0.684, 0.470), (-0.679, 0.461), (-0.674, 0.452), (-0.669, 0.442), (-0.663, 0.433), (-0.658, 0.424), (-0.652, 0.415), (-0.645, 0.405), (-0.637, 0.395), (-0.630, 0.385), (-0.621, 0.375), (-0.612, 0.365), (-0.602, 0.354), (-0.591, 0.342), (-0.579, 0.330), (-0.566, 0.316), (-0.552, 0.302), (-0.537, 0.287), (-0.520, 0.270), (0.451, -0.701), (0.468, -0.716), (0.486, -0.728), (0.506, -0.737), (0.526, -0.744), (0.547, -0.748), (0.569, -0.750), (0.590, -0.748), (0.611, -0.744), (0.631, -0.737), (0.651, -0.728), (0.670, -0.716), (0.687, -0.701), (0.702, -0.684), (0.714, -0.665), (0.723, -0.646), (0.730, -0.625), (0.734, -0.604), (0.735, -0.583), (0.734, -0.562), (0.730, -0.541), (0.723, -0.520), (0.714, -0.501), (0.702, -0.482), (0.687, -0.465), (-0.302, 0.523), (-0.317, 0.539), (-0.331, 0.553), (-0.344, 0.565), (-0.356, 0.577), (-0.367, 0.588), (-0.378, 0.598), (-0.388, 0.607), (-0.397, 0.615), (-0.406, 0.623), (-0.415, 0.630), (-0.424, 0.637), (-0.433, 0.644), (-0.441, 0.649), (-0.449, 0.655), (-0.458, 0.660), (-0.466, 0.665), (-0.475, 0.670), (-0.483, 0.674), (-0.492, 0.679), (-0.501, 0.683), (-0.509, 0.688), (-0.518, 0.692), (-0.527, 0.695), (-0.536, 0.699), (-0.547, 0.703), (-0.557, 0.707), (-0.568, 0.710), (-0.580, 0.713), (-0.592, 0.717), (-0.605, 0.720), (-0.619, 0.723), (-0.634, 0.726), (-0.651, 0.730), (-0.669, 0.734), (-0.688, 0.738), (-0.709, 0.742), (-0.750, 0.750)),
)

def _draw_icon(cv, kind: str, cx: float, cy: float, size: float, color: str,
               width: float = 0.0) -> None:
    """手绘一个模式图标：全部用同一种线宽描边，所以六个看起来一样粗。

    坐标用 -1..1 的归一化空间，再按 size 缩放；width 不传就按 size 自动算。
    """
    r = size / 2.0
    if width <= 0:
        width = max(1.4, size * 0.062)
    line = dict(fill=color, width=width, capstyle="round", joinstyle="round")

    def p(x, y):
        return cx + x * r, cy + y * r

    def poly(points, close=False):
        flat = []
        for x, y in points:
            px, py = p(x, y)
            flat.extend((px, py))
        if close:
            flat.extend(flat[:2])
        cv.create_line(*flat, **line)

    def circle(x, y, rad):
        a = p(x - rad, y - rad)
        b = p(x + rad, y + rad)
        cv.create_oval(a[0], a[1], b[0], b[1], outline=color, width=width)

    def dot(x, y, rad=0.075):
        circle(x, y, rad)

    def qmark(x, y, scale=1.0):
        """问号：用折线拼，比圆弧在 40px 下更清楚。"""
        s = 0.34 * scale
        poly([(x - s * 0.62, y - s * 0.30), (x - s * 0.42, y - s * 0.72),
              (x + s * 0.10, y - s * 0.80), (x + s * 0.58, y - s * 0.50),
              (x + s * 0.46, y - s * 0.08), (x, y + s * 0.10),
              (x, y + s * 0.44)])
        dot(x, y + s * 0.95, 0.075)

    if kind == "unstego":                      # 圆 + 勾
        circle(0, 0, 0.88)
        poly([(-0.40, 0.02), (-0.12, 0.34), (0.46, -0.38)])
    elif kind == "hash":                       # 铅笔 + 底线（照 pen-line.svg）
        # 铅笔：笔尖朝左下、笔冠圆头、笔身空心描边，照 pen-line.svg
        # 铅笔：直接plot pen-line.svg 的 path（已采样成折线），一点都不自己发挥
        for stroke in PEN_STROKES:
            poly(list(stroke))
    elif kind == "stego":                      # 文件 + 问号
        poly([(-0.72, -0.86), (0.22, -0.86), (0.66, -0.42), (0.66, 0.86),
              (-0.72, 0.86)], close=True)
        poly([(0.22, -0.86), (0.22, -0.42), (0.66, -0.42)])
        qmark(-0.04, 0.06, 1.15)
    elif kind == "poly":                       # 立方体三面（照 cube-escape.svg）
        a = (0.703, -0.404)                    # 右上
        b = (-0.005, -0.812)                   # 上顶点
        c = (-0.707, -0.407)                   # 左上
        d = (0.0, 0.001)                       # 中心
        e = (-0.707, 0.404)                    # 左下
        f = (0.0, 0.812)                       # 下顶点
        g = (0.703, 0.407)                     # 右下
        poly([a, b, c, d], close=True)         # 顶面
        poly([d, c, e, f], close=True)         # 左面
        poly([a, d, f, g], close=True)         # 右面
    elif kind == "ui":                         # 窗口布局
        poly([(-0.88, -0.74), (0.88, -0.74), (0.88, 0.74), (-0.88, 0.74)],
             close=True)
        poly([(-0.88, -0.40), (0.88, -0.40)])
        for dx in (-0.66, -0.46, -0.26):
            dot(dx, -0.57, 0.062)
        poly([(0.18, -0.40), (0.18, 0.74)])
        poly([(-0.88, 0.16), (0.18, 0.16)])
    elif kind == "help":                       # 指针 + 圆问号（照 question-mark-cursor.svg）
        poly([(-0.92, -0.60), (-0.30, 0.86), (-0.16, 0.30),
              (0.44, 0.66), (0.10, 0.16), (0.62, 0.04)], close=True)
        poly([(0.38, -0.60), (0.56, -0.72), (0.74, -0.58),
              (0.72, -0.38), (0.56, -0.30)])    # 问号的钩
        poly([(0.56, -0.30), (0.56, 0.06)])    # 竖
        dot(0.56, 0.30, 0.080)                 # 点
    else:
        circle(0, 0, 0.7)


class ModeBar(tk.Frame):
    """右上角排一行模式图标，点哪个就切哪一页。

    （球体那套「点开再飞出一圈小球」太占画面，已经放弃，改用一排小圆钮：
    选中的那颗是主色，其余是灰的。）
    """

    SIZE = 46
    GAP = 8

    def __init__(self, master, palette: dict, titles: list, on_pick) -> None:
        tk.Frame.__init__(self, master, bg=palette["bg"])
        self.pal = palette
        self._titles = list(titles)
        self._on_pick = on_pick
        self._current = 0
        self._photos = {}
        self._canvases = []
        for index in range(len(self._titles)):
            canvas = tk.Canvas(self, width=self.SIZE, height=self.SIZE,
                               bg=palette["bg"], highlightthickness=0, bd=0,
                               cursor="hand2")
            canvas.pack(side="left", padx=(0, self.GAP))
            canvas.bind("<Button-1>", lambda _e, i=index: self._click(i))
            canvas.bind("<Enter>", lambda _e, i=index: self._tint(i, True))
            canvas.bind("<Leave>", lambda _e, i=index: self._tint(i, False))
            self._canvases.append(canvas)
        self.refresh()

    def _photo(self, index: int, tone: int):
        """tone：0=未选中 1=选中 2=悬停。只画图案，不画球底。"""
        key = (index, tone, self.pal["accent"], self.pal["muted"])
        photo = self._photos.get(key)
        if photo is not None:
            return photo
        if tone == 1:
            color = self.pal["accent"]
        elif tone == 2:
            color = _mix(self.pal["muted"], self.pal["accent"], 0.45)
        else:
            color = self.pal["muted"]
        return None

    def _paint(self, index: int, tone: int) -> None:
        canvas = self._canvases[index]
        canvas.delete("all")
        canvas.configure(bg=self.pal["bg"])
        if tone == 1:
            color = self.pal["accent"]
        elif tone == 2:
            color = _mix(self.pal["muted"], self.pal["accent"], 0.45)
        else:
            color = self.pal["muted"]
        kind = MODE_ORDER[index % len(MODE_ORDER)]
        _draw_icon(canvas, kind, self.SIZE / 2.0, self.SIZE / 2.0,
                   self.SIZE * 0.86, color)

    def refresh(self, palette=None) -> None:
        if palette is not None:
            self.pal = palette
        self._photos.clear()
        _ORB_CACHE.clear()
        self.configure(bg=self.pal["bg"])
        for index, canvas in enumerate(self._canvases):
            canvas.configure(bg=self.pal["bg"])
            self._paint(index, 1 if index == self._current else 0)

    def set_current(self, index: int) -> None:
        index = max(0, min(int(index), len(self._titles) - 1))
        if index != self._current:
            self._current = index
            self.refresh()

    def _click(self, index: int) -> None:
        if index == self._current:
            return
        self._current = index
        self.refresh()
        if callable(self._on_pick):
            self._on_pick(index)

    def _tint(self, index: int, inside: bool) -> None:
        if index == self._current:
            return
        self._paint(index, 2 if inside else 0)

class RoundTabs(tk.Frame):
    """自绘页签容器：上面一排圆角页签头，下面叠放各页内容。

    对外接口和 ttk.Notebook 对齐（add / select / index / tabs / tab），
    这样界面里原来的调用代码几乎不用改。
    """

    def __init__(self, parent, palette: dict) -> None:
        tk.Frame.__init__(self, parent, bg=palette["bg"])
        self.pal = palette
        self.bar = tk.Frame(self, bg=palette["bg"])
        self.bar.pack(fill="x", pady=(0, 8))
        self.body = tk.Frame(self, bg=palette["bg"])
        self.body.pack(fill="both", expand=True)
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)
        self._frames: list = []
        self._heads: list = []
        self._titles: list = []
        self._current = 0
        self.on_change = None          # 切页签时通知外面（用来改顶部「当前模式」）

    # ---- 页签栏 ----
    def add(self, frame, text: str = "") -> None:
        index = len(self._frames)
        self._frames.append(frame)
        self._titles.append(text)
        head = _TabHead(self.bar, text, self.pal, lambda i=index: self.select(i))
        # 用 grid + uniform 让所有页签平分这条栏的宽度：页签再多也不会被挤出窗口
        self.bar.columnconfigure(index, weight=1, uniform="tabs")
        head.grid(row=0, column=index, sticky="ew", padx=(0, 6))
        self._heads.append(head)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.grid_remove()
        self.select(self._current if index else 0)

    def _sync(self) -> None:
        for i, frame in enumerate(self._frames):
            if i == self._current:
                frame.grid(sticky="nsew")
            else:
                frame.grid_remove()
        for i, head in enumerate(self._heads):
            head.active = i == self._current
            head._draw()

    def select(self, index) -> None:
        if not self._frames:
            return
        self._current = max(0, min(int(index), len(self._frames) - 1))
        self._sync()
        if callable(getattr(self, "on_change", None)):
            try:
                self.on_change(self._current)
            except Exception:  # noqa: BLE001 - 回调出错不该卡住切页
                pass

    def index(self, which="current") -> int:
        if which == "current":
            return self._current
        return int(which)

    def tabs(self) -> tuple:
        return tuple(str(f) for f in self._frames)

    def tab(self, index, option=None, **kw) -> None:
        # 两种调用方式都要认：tab(i, "text", text="…") 和 tab(i, text="…")
        if "text" in kw:
            self._titles[int(index)] = kw["text"]
            self._heads[int(index)].set_text(kw["text"])
            return None
        if option == "text":
            return self._titles[int(index)]
        return None

    def refresh(self, palette: dict) -> None:
        self.pal = palette
        self.configure(bg=palette["bg"])
        self.bar.configure(bg=palette["bg"])
        self.body.configure(bg=palette["bg"])
        for head in self._heads:
            head.pal = palette
            head.refresh()


def ui_config_path() -> Path:
    """配置文件位置：优先 %APPDATA%\\FiTools\\ui.json。"""
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / "FiTools" / "ui.json"
    return Path.home() / ".fitools" / "ui.json"


def _migrate_old_config() -> None:
    """老版本叫 Fishbelly，配置留在 %APPDATA%\\Fishbelly；
    改名后第一次启动把那份搬过来，调好的配色不用重设。"""
    base = os.environ.get("APPDATA")
    if not base:
        return
    new_path = ui_config_path()
    if new_path.exists():
        return
    old_path = Path(base) / "Fishbelly" / "ui.json"
    if not old_path.is_file():
        return
    try:
        new_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(old_path, new_path)
    except Exception:  # noqa: BLE001
        pass


def load_ui_config() -> dict:
    """读配置；文件缺失、损坏、字段类型不对时一律退回默认值。"""
    cfg = dict(UI_DEFAULTS)
    _migrate_old_config()
    path = ui_config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cfg
    if not isinstance(raw, dict):
        return cfg
    if raw.get("ui_rev") != UI_REV:
        return cfg                     # 老版本配置：整份换成新皮肤，别留着旧配色
    for key, default in UI_DEFAULTS.items():
        value = raw.get(key)
        if isinstance(default, int) and isinstance(value, int):
            cfg[key] = value
        elif isinstance(default, str) and isinstance(value, str) and value.strip():
            cfg[key] = value
        elif isinstance(default, list) and isinstance(value, list):
            titles = [v for v in value if isinstance(v, str)]
            if len(titles) == len(default):
                cfg[key] = titles
    # 数值兜底，别让用户填个 0 或负数把窗口搞没
    cfg["font_size"] = min(20, max(8, int(cfg["font_size"])))
    cfg["window_w"] = min(2400, max(640, int(cfg["window_w"])))
    cfg["window_h"] = min(1600, max(480, int(cfg["window_h"])))
    titles = cfg.get("tab_titles")
    if (isinstance(titles, list) and len(titles) == 6
            and titles[4].strip() == "⑤ 说明" and titles[5].strip() == "⑥ 界面"):
        titles[4], titles[5] = "⑤ 界面", "⑥ 说明"   # 老配置：界面临到说明前面
    return cfg


def save_ui_config(cfg: dict) -> Path:
    path = ui_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path

# --------------------------------------------------------------------------- #
# 诊断开关：把环境变量 STEGOBOX_TRACE 指到一个日志文件，程序就会把关键步骤写进去，
# 并在启动 5 秒后把各个线程的调用栈也 dump 进来 —— 专门用来给「看着像卡死」的问题取证。
# 平时不设这个变量就完全不产生任何额外动作。
# --------------------------------------------------------------------------- #
_TRACE_PATH: Optional[Path] = None
_TRACE_LOCK = threading.Lock()


def _trace(msg: str) -> None:
    if _TRACE_PATH is None:
        return
    line = f"[{time.strftime('%H:%M:%S')}] {msg}\n"
    with _TRACE_LOCK:
        for _ in range(5):          # 多个线程同时写，偶尔会撞上共享冲突，重试几次
            try:
                with open(_TRACE_PATH, "a", encoding="utf-8") as fp:
                    fp.write(line)
                return
            except OSError:
                time.sleep(0.02)
            except Exception:
                return


class _NullStream:
    """无控制台（打包成 --windowed 的 exe）时 sys.stdout/stderr 是 None，
    任何 print 都会抛 AttributeError —— 这里兜底一个黑洞流，不会崩也不会卡。"""

    def write(self, text) -> int:
        return len(text) if text else 0

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def reconfigure(self, **kwargs) -> None:
        pass

    def close(self) -> None:
        pass


def _ensure_streams() -> None:
    """保证 sys.stdout / sys.stderr 至少能写，避免窗口版里 print 把程序弄崩。"""
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, _NullStream())


def _start_trace() -> None:
    """按 STEGOBOX_TRACE 环境变量启动诊断：步骤日志 + 定时线程栈快照。"""
    global _TRACE_PATH
    raw = os.environ.get("STEGOBOX_TRACE", "").strip()
    if not raw or _TRACE_PATH is not None:
        return
    try:
        _TRACE_PATH = Path(raw).expanduser()
        _TRACE_PATH.write_text("", encoding="utf-8")
    except Exception:
        _TRACE_PATH = None
        return
    _trace(f"启动 v{APP_VERSION} argv={sys.argv[1:]!r} cwd={os.getcwd()} "
           f"frozen={getattr(sys, 'frozen', False)}")

    def loop() -> None:
        time.sleep(5.0)
        for _ in range(6):
            try:
                frames = sys._current_frames()
                block = [f"\n===== {time.strftime('%H:%M:%S')} 共 {len(frames)} 个线程 =====\n"]
                for tid, frame in frames.items():
                    block.append(f"--- thread {tid} ---\n")
                    block.append("".join(traceback.format_stack(frame)))
                with _TRACE_LOCK:
                    with open(_TRACE_PATH, "a", encoding="utf-8") as fp:
                        fp.write("".join(block))
            except Exception:
                pass
            time.sleep(4.0)

    threading.Thread(target=loop, daemon=True).start()

VIDEO_EXTS = {
    ".mp4", ".mkv", ".mov", ".avi", ".flv", ".webm",
    ".m4v", ".ts", ".mpg", ".mpeg", ".wmv", ".rmvb",
}
IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp",
    ".tif", ".tiff", ".avif",
}
MEDIA_EXTS = VIDEO_EXTS | IMAGE_EXTS
# 已经压过一遍的格式：再 DEFLATE 一遍几乎压不动，只会白白烧 CPU，
# 所以打包时直接 STORED（存原样），大视频/大压缩包能快一两个数量级。
STORED_EXTS = MEDIA_EXTS | {
    ".zip", ".7z", ".rar", ".gz", ".bz2", ".xz", ".zst", ".lz4", ".cab",
    ".mp3", ".aac", ".flac", ".ogg", ".opus", ".m4a", ".wma", ".ape",
    ".mkv", ".webm", ".heic", ".heif",
    ".pdf", ".apk", ".jar", ".docx", ".xlsx", ".pptx", ".epub", ".ods", ".odp",
    ".psd", ".ai", ".sketch", ".blend", ".fbx", ".obj",
}

CHUNK = 1024 * 1024
EOCD_SIG = b"PK\x05\x06"
Z64_EOCD_SIG = b"PK\x06\x06"
Z64_LOCATOR_SIG = b"PK\x06\x07"
LOCAL_SIG = b"PK\x03\x04"
CEN_SIG = b"PK\x01\x02"
ARCHIVE_SIGS = (LOCAL_SIG, EOCD_SIG, Z64_EOCD_SIG, Z64_LOCATOR_SIG)
TAIL_WINDOW = 4 * 1024 * 1024          # 尾部搜索窗口（容得下 64KB 注释 + 哈希修改字节）
MAX_HASH_BYTES = 4096                  # 哈希修改器一次最多追加多少字节

# ---- 口令加密块（拼在外壳末尾，替代明文 ZIP）----
ENC_MAGIC = b"SBXCRYPT"                # 加密块起点标记
ENC_END_MAGIC = b"SBXENDMARK"          # 加密块终点标记（后面紧跟 8 字节明文长度）
ENC_VERSION = 1
_SALT_LEN = 16
_NONCE_LEN = 8
_CHECK_LEN = 16                        # 用于“密码对不对”的快速校验值
_TAG_LEN = 32                          # 用于“数据有没有被篡改”的完整性签名
ENC_HEADER_LEN = len(ENC_MAGIC) + 1 + 8 + _SALT_LEN + _NONCE_LEN + _CHECK_LEN + _TAG_LEN  # 89
ENC_END_LEN = len(ENC_END_MAGIC) + 8                                                      # 18
SCRYPT_N = 2 ** 15                     # 密钥派生强度：约 32 MB 内存、0.1 s
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 128 * 1024 * 1024      # OpenSSL 默认只给 32MB，要显式放宽
ENC_CHUNK = 256 * 1024                 # 加/解密分块大小（属于格式的一部分，别随便改）
_MIN_PASSWORD = 1

Progress = Optional[Callable[[int, int], None]]


class StegoError(Exception):
    """可预期的业务错误，GUI/CLI 里温和提示，不打印堆栈。"""


# --------------------------------------------------------------------------- #
# 小工具函数
# --------------------------------------------------------------------------- #
def human_size(num: float) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if num < 1024 or unit == units[-1]:
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.2f} {unit}"
        num /= 1024.0
    return f"{num:.2f} TB"


def media_kind(path: os.PathLike | str) -> str:
    """返回 '视频' / '图片' / ''（不认识就当普通文件）。"""
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXTS:
        return "视频"
    if ext in IMAGE_EXTS:
        return "图片"
    return ""


def default_output(src: os.PathLike | str, cover: os.PathLike | str) -> Path:
    """默认输出：与原内容同目录、名字加 _hidden、后缀跟外壳一致。"""
    src_p, cover_p = Path(src), Path(cover)
    base = src_p.stem if src_p.is_file() else src_p.name
    return src_p.with_name(f"{base}_hidden{cover_p.suffix.lower()}")


_STAGING_DIRNAME = "FiTools-tmp"
# 系统临时目录至少要有这么多空余，才把临时文件放过去；
# 否则宁可用输出目录（同盘、空间大），避免把 C 盘塞满或写到一半失败。
_MIN_FREE_BYTES = 1536 * 1024 * 1024
_SPACE_HEADROOM = 1.6


def _free_bytes(path: Path) -> int:
    try:
        return shutil.disk_usage(str(path)).free
    except Exception:  # noqa: BLE001 - 查不到就当作够用
        return -1


def _staging_dirs(out_dir: Path, need_bytes: int = 0) -> list:
    """放临时文件的候选目录，按优先级排。

    输出目录排第一：它刚被 `_check_writable` 验过能写，把临时文件放这里
    既不用跨盘拷来拷去，也不会撞上安全软件对「系统临时目录」的拦截
    （那会让创建临时文件直接卡死，而不是报错）。
    输出目录所在分区放不下时，再退到系统临时目录。
    """
    dirs: list = [out_dir]
    try:
        tmp_dir = _user_tmp_root() / _STAGING_DIRNAME
    except Exception:
        return dirs
    need = max(_MIN_FREE_BYTES, int(need_bytes * _SPACE_HEADROOM))
    free = _free_bytes(out_dir if out_dir.exists() else out_dir.parent)
    if free >= 0 and free < need:
        dirs.insert(0, tmp_dir)          # 输出目录空间不够，临时文件改放系统临时目录
    if tmp_dir not in dirs:
        dirs.append(tmp_dir)
    return dirs


def _make_temp_file(out_dir: Path, suffix: str, need_bytes: int = 0) -> Path:
    """在能用的目录里建一个临时文件（只占名字，用完由调用方删除）。"""
    last: object = None
    for directory in _staging_dirs(out_dir, need_bytes):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".stegobox_", suffix=suffix,
                                        dir=str(directory))
            os.close(fd)
            return Path(name)
        except Exception as exc:  # noqa: BLE001 - 换个目录再试
            last = exc
    raise StegoError(
        f"建不了临时文件（系统临时目录和 {out_dir} 都写不进去）：{last}\n"
        "如果有安全软件在保护这个文件夹，换个输出目录（比如 D 盘）再试。"
    )


def _check_writable(dir_path: Path) -> None:
    """输出目录写不进去时立刻报错，而不是卡在写文件那一步。"""
    probe = dir_path / ".stegobox_write_test"
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except Exception as exc:  # noqa: BLE001
        raise StegoError(
            f"输出目录写不进去：{dir_path}\n（{type(exc).__name__}: {exc}）\n"
            "如果这个文件夹被安全软件或系统保护着（桌面/视频/文档比较常见，"
            "它们下面的子文件夹同样受保护，往里建子文件夹没用），换到别的地方就行："
            "D 盘新建一个普通文件夹，或者在自己的用户目录（C:\\Users\\<你的用户名>）下"
            "新建一个普通文件夹。"
        )


_FALLBACK_DIRNAME = "FiTools 输出"


def _user_home() -> Optional[Path]:
    """真正的用户目录。

    注意：打包成 exe 之后 PyInstaller 会把临时目录（有时还有 ~）重定向到
    exe 所在目录，所以这里显式读 USERPROFILE，不能依赖 Path.home()。
    """
    for key in ("USERPROFILE", "HOME"):
        raw = os.environ.get(key)
        if not raw:
            continue
        cand = Path(raw)
        if cand.is_absolute() and cand.is_dir():
            return cand
    return None


def _user_tmp_root() -> Path:
    """系统临时目录（打包成 exe 后也可靠）。"""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cand = Path(local) / "Temp"
        if cand.is_dir():
            return cand
    home = _user_home()
    if home is not None:
        cand = home / "AppData" / "Local" / "Temp"
        if cand.is_dir():
            return cand
    return Path(tempfile.gettempdir())


_FALLBACK_NOTES: list = []


def _pick_writable_fallback() -> Optional[Path]:
    """输出目录被系统保护时，找一个肯定能写的地方。

    优先用户目录下的普通文件夹（不在「受控文件夹访问」的默认保护名单里），
    实在不行退到系统临时目录。试过但失败的候选会记进 _FALLBACK_NOTES，
    好在报错时一并告诉用户到底哪里也写不了。
    """
    _FALLBACK_NOTES.clear()
    candidates: list = []
    home = _user_home()
    if home is not None:
        candidates.append(home / _FALLBACK_DIRNAME)
    else:
        _FALLBACK_NOTES.append("读不到 USERPROFILE，不知道用户目录在哪")
    try:
        candidates.append(_user_tmp_root() / _FALLBACK_DIRNAME)
    except Exception as exc:  # noqa: BLE001
        _FALLBACK_NOTES.append(f"系统临时目录不可用 → {type(exc).__name__}: {exc}")
    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".stegobox_write_test"
            probe.write_bytes(b"")
            probe.unlink()
            return cand
        except Exception as exc:  # noqa: BLE001 - 试下一个
            _FALLBACK_NOTES.append(f"{cand} → {type(exc).__name__}: {exc}")
            continue
    return None


def _process_diag() -> str:
    """给排查用的进程环境摘要：沙箱/受限令牌是这类「到处都写不进去」的常见元凶。"""
    parts = []
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            advapi32.OpenProcessToken.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)
            ]
            advapi32.OpenProcessToken.restype = wintypes.BOOL
            advapi32.GetTokenInformation.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
            ]
            advapi32.GetTokenInformation.restype = wintypes.BOOL
            advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
            advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
            advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

            token = wintypes.HANDLE()
            if advapi32.OpenProcessToken(
                kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
            ):
                app = wintypes.DWORD(0)
                got = wintypes.DWORD(0)
                if advapi32.GetTokenInformation(
                    token, 29, ctypes.byref(app), ctypes.sizeof(app), ctypes.byref(got)
                ):
                    parts.append("沙箱容器=%s" % ("是" if app.value else "否"))

                size = wintypes.DWORD(0)
                advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
                if size.value:
                    buf = ctypes.create_string_buffer(size.value)
                    if advapi32.GetTokenInformation(
                        token, 25, ctypes.cast(buf, ctypes.c_void_p),
                        size.value, ctypes.byref(size)
                    ):
                        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
                        count = advapi32.GetSidSubAuthorityCount(sid)[0]
                        rid = advapi32.GetSidSubAuthority(sid, count - 1)[0]
                        name = {
                            0x1000: "低(受限)",
                            0x2000: "中(普通)",
                            0x3000: "高(管理员)",
                            0x4000: "系统",
                        }.get(rid, hex(rid))
                        parts.append(f"权限级别={name}")
                kernel32.CloseHandle(token)
        except Exception as exc:  # noqa: BLE001 - 诊断信息本身绝不能拖垮程序
            parts.append(f"令牌检测失败({type(exc).__name__})")
    parts.append(f"用户目录={os.environ.get('USERPROFILE') or '?'}")
    parts.append(f"TEMP={os.environ.get('TEMP') or '?'}")
    return " | ".join(parts)


def _fallback_detail() -> str:
    """把兜底失败的原因拼成一段给人看的话。"""
    if not _FALLBACK_NOTES:
        return ""
    lines = "\n".join(f"· {n}" for n in _FALLBACK_NOTES)
    return (
        f"\n\n我也自动试过换地方存，但这些位置同样写不进去：\n{lines}\n"
        "请手动换到别处（比如 D 盘新建个普通文件夹）。\n\n"
        f"[{APP_TITLE}] {_process_diag()}"
    )


def file_digests(path: os.PathLike | str) -> dict:
    """流式计算 MD5 / SHA-256。"""
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with open(path, "rb") as fp:
        while True:
            chunk = fp.read(CHUNK)
            if not chunk:
                break
            md5.update(chunk)
            sha.update(chunk)
    return {"md5": md5.hexdigest(), "sha256": sha.hexdigest()}


def _emit(cb: Progress, done: int, total: int) -> None:
    if cb is not None and total > 0:
        cb(min(done, total), total)


# --------------------------------------------------------------------------- #
# 打包：把文件/文件夹压成 ZIP
# --------------------------------------------------------------------------- #
def _iter_entries(src: Path):
    """产出 (zip 内路径, 磁盘路径或 None)。None 表示空目录。"""
    if src.is_file():
        yield src.name, src
        return
    root = src.name
    yield root + "/", None
    for item in sorted(src.rglob("*")):
        arc = f"{root}/{item.relative_to(src).as_posix()}"
        yield (arc + "/", None) if item.is_dir() else (arc, item)


def build_zip(src: os.PathLike | str, zip_path: os.PathLike | str,
              progress: Progress = None) -> dict:
    """把 src（文件或文件夹）压缩到 zip_path，返回统计信息。

    这里没用 `zf.write()`，而是自己分块读写：一来大文件也能报进度，
    二来能对已经压过的格式（视频、图片、压缩包…）跳过 DEFLATE。
    """
    src = Path(src)
    entries = list(_iter_entries(src))
    files = [(arc, path) for arc, path in entries if path is not None]
    total = sum(path.stat().st_size for _, path in files) or 1
    done = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=6, allowZip64=True) as zf:
        for arc, path in entries:
            if path is None:
                zf.writestr(zipfile.ZipInfo(arc), b"")
                continue
            info = zipfile.ZipInfo.from_file(path, arc)
            if path.suffix.lower() in STORED_EXTS:
                info.compress_type = zipfile.ZIP_STORED
            big = path.stat().st_size >= 0xFFFFFFFF - 0x10000   # 4 GB 附近才启用 ZIP64
            with open(path, "rb") as fin, zf.open(info, "w", force_zip64=big) as fout:
                while True:
                    chunk = fin.read(CHUNK)
                    if not chunk:
                        break
                    fout.write(chunk)
                    done += len(chunk)
                    _emit(progress, done, total)
            _emit(progress, done, total)
        # 明文 ZIP 本来是确定性的：同样的输入每次字节完全一样，产物哈希也就一样。
        # 塞一段随机注释进去，同一份内容每次产出的哈希都不同，能躲开按哈希查重；
        # 注释是 ZIP 的合法字段，解压软件一律忽略，不影响打开。
        zf.comment = secrets.token_bytes(24)
    _emit(progress, 1, 1)
    return {"files": len(files), "raw_size": total}


# --------------------------------------------------------------------------- #
# 口令加密：ZIP 再套一层「scrypt 派生密钥 + HMAC-SHA256 密钥流 + HMAC 完整性签名」
# --------------------------------------------------------------------------- #
def _derive_keys(password: str, salt: bytes) -> tuple:
    """用 scrypt 从口令派生（加密密钥, 认证密钥）；salt 每次随机，故每次结果都不同。"""
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt,
                        n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=64,
                        maxmem=SCRYPT_MAXMEM)
    return dk[:32], dk[32:]


def _keystream(enc_key: bytes, nonce: bytes, counter: int, n: int) -> bytes:
    """生成 n 字节密钥流：SHAKE-256(加密密钥 ‖ nonce ‖ 分块序号) 的一次扩展输出。

    SHAKE-256 是可扩展输出函数（XOF），一次调用就能吐出整块密钥流，
    比「每 32 字节做一次 HMAC」快一两个数量级，而安全强度等价于 256 位。
    """
    return hashlib.shake_256(enc_key + nonce + struct.pack(">Q", counter)).digest(n)


def _xor_bytes(data: bytes, stream: bytes) -> bytes:
    """按字节异或。用大整数一次性算，比逐字节 map 快一两个数量级。

    两块长度一定相同（密钥流就是按块长生成的），所以不用担心对齐。
    """
    n = len(data)
    if n == 0:
        return b""
    return (int.from_bytes(data, "little") ^ int.from_bytes(stream, "little")).to_bytes(n, "little")


def _scale_progress(cb: Progress, lo: float, hi: float) -> Progress:
    """把某个阶段自己的 0~100% 映射到整体进度条的一段区间上。"""
    if cb is None:
        return None

    def wrapped(done: int, total: int) -> None:
        pct = done / total if total else 0.0
        cb(int(lo + pct * (hi - lo)), 100)

    return wrapped


# --------------------------------------------------------------------------- #
# 通用加密：标准 ZIP 口令加密（ZipCrypto）与 WinZip AES-256
#
# 这两种都是「解压软件自己就认」的格式：把成品后缀改回 .zip，WinRAR /
# 7-Zip / Bandizip / 手机上的 ZArchiver 输入密码就能解开，不装本工具也行。
# --------------------------------------------------------------------------- #
ENC_MODE_STD = "std"         # 传统 ZIP 口令加密，兼容性最好
ENC_MODE_AES = "aes"         # WinZip AES-256，兼容性同样好，强度高
ENC_MODE_7Z = "7z"           # 7z + 加密文件名，连"里面有哪些文件"都看不到
ENC_MODE_LEGACY = "legacy"   # 旧版 SBXCRYPT 加密块，只有本工具能解

ENC_MODE_LABELS = {
    ENC_MODE_STD: "标准 ZIP 密码",
    ENC_MODE_AES: "AES-256 加密 ZIP",
    ENC_MODE_7Z: "7z · 加密文件名",
    ENC_MODE_LEGACY: "旧式加密块",
}

# 下拉框里放不下那么长的说明，界面用这套短标签（只是显示不同，内部代号一致）
ENC_MODE_SHORT = {
    ENC_MODE_STD: "标准 ZIP 密码",
    ENC_MODE_AES: "AES-256 加密",
    ENC_MODE_7Z: "7z 加密文件名",
    ENC_MODE_LEGACY: "旧式加密块",
}

# 7z 模式：7z 数据（文件名加密）装进一个普通 ZIP 的套壳里
SEVEN_ZIP_ENTRY = "data.7z"
SEVEN_ZIP_SIG = b"7z\xbc\xaf\x27\x1c"
# 旧版（v1.6.0）的裸 7z 块：头 16 字节 + 7z 数据 + 尾标记 18 字节，保留下来只为能解旧成品
Z7_MAGIC = b"SBX7Z\x00\x00\x00"
Z7_HEAD_LEN = 16

AES_METHOD = 99              # WinZip AES 在 ZIP 里使用的压缩方法号


def enc_mode_from_label(label: str) -> str:
    """把下拉框里显示的中文标签翻回内部代号。"""
    for table in (ENC_MODE_LABELS, ENC_MODE_SHORT):
        for mode, text in table.items():
            if text == label:
                return mode
    return ENC_MODE_STD


def _crc_table() -> list:
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        table.append(c)
    return table


_CRC_TABLE = _crc_table()


class _ZipCrypto:
    """传统 PKZIP 2.0 加密（ZipCrypto）的密钥流。

    三个 32 位状态，每处理一个字节更新一次。加密和解密是同一个异或运算，
    区别只在于更新状态时喂进去的字节：两个方向都用「明文」那个字节。
    """

    def __init__(self, password: str):
        self.k0 = 0x12345678
        self.k1 = 0x23456789
        self.k2 = 0x34567890
        for byte in password.encode("utf-8"):
            self._update(byte)

    def _update(self, byte: int) -> None:
        table = _CRC_TABLE
        self.k0 = (self.k0 >> 8) ^ table[(self.k0 ^ byte) & 0xFF]
        self.k1 = ((self.k1 + (self.k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
        self.k2 = (self.k2 >> 8) ^ table[(self.k2 ^ ((self.k1 >> 24) & 0xFF)) & 0xFF]

    def encrypt(self, data: bytes) -> bytes:
        out = bytearray(len(data))
        k0, k1, k2, table = self.k0, self.k1, self.k2, _CRC_TABLE
        for i, byte in enumerate(data):
            t = (k2 | 2) & 0xFFFF
            out[i] = byte ^ (((t * (t ^ 1)) >> 8) & 0xFF)
            k0 = (k0 >> 8) ^ table[(k0 ^ byte) & 0xFF]
            k1 = ((k1 + (k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
            k2 = (k2 >> 8) ^ table[(k2 ^ ((k1 >> 24) & 0xFF)) & 0xFF]
        self.k0, self.k1, self.k2 = k0, k1, k2
        return bytes(out)

    def decrypt(self, data: bytes) -> bytes:
        out = bytearray(len(data))
        k0, k1, k2, table = self.k0, self.k1, self.k2, _CRC_TABLE
        for i, byte in enumerate(data):
            t = (k2 | 2) & 0xFFFF
            plain = byte ^ (((t * (t ^ 1)) >> 8) & 0xFF)
            out[i] = plain
            k0 = (k0 >> 8) ^ table[(k0 ^ plain) & 0xFF]
            k1 = ((k1 + (k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
            k2 = (k2 >> 8) ^ table[(k2 ^ ((k1 >> 24) & 0xFF)) & 0xFF]
        self.k0, self.k1, self.k2 = k0, k1, k2
        return bytes(out)

    def encrypt_header(self, check: int) -> bytes:
        """12 字节加密头：11 个随机字节 + 1 个校验字节。

        设了 data descriptor 时，解压端用 DOS 时间的高字节来核对密码是否正确。
        """
        return self.encrypt(secrets.token_bytes(11) + bytes([check & 0xFF]))


def _dos_datetime(ts: Optional[float]) -> tuple:
    """把时间戳转成 ZIP 用的 (DOS 时间, DOS 日期)。ZIP 最早只认到 1980 年。"""
    when = time.localtime(ts) if ts is not None else time.localtime()
    if when.tm_year < 1980:
        when = time.localtime(315532800)          # 1980-01-01
    dos_time = (when.tm_hour << 11) | (when.tm_min << 5) | (when.tm_sec // 2)
    dos_date = ((when.tm_year - 1980) << 9) | (when.tm_mon << 5) | when.tm_mday
    return dos_time & 0xFFFF, dos_date & 0xFFFF


def build_zipcrypto_zip(src: os.PathLike | str, out_path: os.PathLike | str,
                        password: str, progress: Progress = None) -> dict:
    """打成「传统 ZIP 口令加密」包。

    ZIP 里每个文件单独加密，所以整包就是一个正常的加密 ZIP：改后缀成 .zip，
    任何解压软件输密码都能解开。代价是 ZipCrypto 强度不高（老式加密）。
    """
    if not password:
        raise StegoError("密码不能为空")
    src_p, out_p = Path(src), Path(out_path)
    entries = list(_iter_entries(src_p))
    files = [(arc, p) for arc, p in entries if p is not None]
    total = sum(p.stat().st_size for _, p in files) or 1
    done = 0
    central: list = []
    with open(out_p, "wb+") as out:
        offset = 0
        for arc, path in entries:
            name_b = arc.encode("utf-8")
            utf8_flag = 0x0800 if max(name_b, default=0) > 0x7F else 0
            # 加密位 + 文件名 UTF-8 + data descriptor（大小/CRC 写在数据后面）
            flags = 0x0001 | utf8_flag | 0x0008
            if path is None:
                mtime, mdate = _dos_datetime(None)
                method = 0
            else:
                mtime, mdate = _dos_datetime(path.stat().st_mtime)
                method = 0 if path.suffix.lower() in STORED_EXTS else 8
            crypto = _ZipCrypto(password)
            head = crypto.encrypt_header((mtime >> 8) & 0xFF)
            local_off = offset
            header = struct.pack(
                "<4sHHHHHIIIHH", LOCAL_SIG, 20, flags, method, mtime, mdate,
                0, 0, 0, len(name_b), 0,
            )
            out.write(header)
            out.write(name_b)
            out.write(head)
            csize = len(head)
            crc = 0
            usize = 0
            if path is not None:
                compressor = (zlib.compressobj(6, zlib.DEFLATED, -15)
                              if method == 8 else None)
                with open(path, "rb") as fin:
                    while True:
                        chunk = fin.read(CHUNK)
                        if not chunk:
                            break
                        crc = zlib.crc32(chunk, crc)
                        usize += len(chunk)
                        block = compressor.compress(chunk) if compressor is not None else chunk
                        if block:
                            enc = crypto.encrypt(block)
                            out.write(enc)
                            csize += len(enc)
                        done += len(chunk)
                        _emit(progress, done, total)
                if compressor is not None:
                    tail = compressor.flush()
                    if tail:
                        enc = crypto.encrypt(tail)
                        out.write(enc)
                        csize += len(enc)
            desc = struct.pack("<4sIII", b"PK\x07\x08", crc & 0xFFFFFFFF, csize, usize)
            out.write(desc)
            offset += len(header) + len(name_b) + csize + len(desc)
            if offset > 0xFFFFFFFF:
                raise StegoError("内容超过 4 GB，传统 ZIP 加密装不下，请改用 AES-256 模式。")
            central.append((name_b, flags, method, mtime, mdate,
                            crc & 0xFFFFFFFF, csize, usize, local_off))
        cd_start = offset
        for name_b, flags, method, mtime, mdate, crc, csize, usize, local_off in central:
            rec = struct.pack(
                "<4sHHHHHHIIIHHHHHII", b"PK\x01\x02", 20, 20, flags, method,
                mtime, mdate, crc, csize, usize, len(name_b), 0, 0, 0, 0, 0, local_off,
            )
            out.write(rec)
            out.write(name_b)
            offset += len(rec) + len(name_b)
        cd_size = offset - cd_start
        out.write(struct.pack("<4sHHHHIIH", EOCD_SIG, 0, 0, len(central),
                              len(central), cd_size, cd_start, 0))
    _emit(progress, 1, 1)
    return {"files": len(files), "raw_size": total}


def _import_pyzipper():
    try:
        import pyzipper                     # noqa: F401
    except Exception as exc:
        raise StegoError(
            "AES-256 模式需要 pyzipper 库，当前环境里没有（打包版自带）。"
            f"可以先用「标准 ZIP 密码」模式。（{exc}）"
        ) from exc
    return pyzipper


def build_aes_zip(src: os.PathLike | str, out_path: os.PathLike | str,
                  password: str, progress: Progress = None) -> dict:
    """打成 WinZip AES-256 加密 ZIP（7-Zip、WinRAR、ZArchiver 都认）。"""
    if not password:
        raise StegoError("密码不能为空")
    pyzipper = _import_pyzipper()
    src_p, out_p = Path(src), Path(out_path)
    entries = list(_iter_entries(src_p))
    files = [(arc, p) for arc, p in entries if p is not None]
    total = sum(p.stat().st_size for _, p in files) or 1
    done = 0
    with pyzipper.AESZipFile(out_p, "w", compression=pyzipper.ZIP_DEFLATED,
                             compresslevel=6, encryption=pyzipper.WZ_AES,
                             allowZip64=True) as zf:
        zf.setpassword(password.encode("utf-8"))
        zf.setencryption(pyzipper.WZ_AES, nbits=256)
        for arc, path in entries:
            if path is None:
                zf.writestr(arc, b"")
                continue
            # 必须用它自己那套 ZipInfo：pyzipper 的 open() 只认 zipinfo_cls 的实例
            info = zf.zipinfo_cls.from_file(path, arc)
            if path.suffix.lower() in STORED_EXTS:
                info.compress_type = pyzipper.ZIP_STORED
            with open(path, "rb") as fin, zf.open(info, "w") as fout:
                while True:
                    chunk = fin.read(CHUNK)
                    if not chunk:
                        break
                    fout.write(chunk)
                    done += len(chunk)
                    _emit(progress, done, total)
    _emit(progress, 1, 1)
    return {"files": len(files), "raw_size": total}


def build_encrypted_zip(src: os.PathLike | str, out_path: os.PathLike | str,
                        password: str, mode: str,
                        progress: Progress = None) -> dict:
    """按加密方式分派：std = 传统 ZIP 口令，aes = WinZip AES-256。"""
    if mode == ENC_MODE_AES:
        return build_aes_zip(src, out_path, password, progress)
    if mode == ENC_MODE_STD:
        return build_zipcrypto_zip(src, out_path, password, progress)
    raise StegoError(f"不认识的加密方式：{mode}")


def _import_py7zr():
    try:
        import py7zr                        # noqa: F401
    except Exception as exc:
        raise StegoError(
            "「7z · 加密文件名」模式需要 py7zr 库，当前环境里没有（打包版自带）。"
            f"可以先用另外两种加密方式。（{exc}）"
        ) from exc
    return py7zr


def build_7z_payload(src: os.PathLike | str, out_path: os.PathLike | str,
                     password: str, progress: Progress = None) -> dict:
    """打成「加密文件名」的 7z，再装进一个普通 ZIP。

    7z 的 `-mhe`（header encryption）会把**文件清单本身**也加密，
    所以不输密码连"里面有几个文件、叫什么"都看不到 —— 这是 ZIP 格式根本做不到的。

    但 7z 是「从文件头往下读」的格式，没法像 ZIP 那样从尾部扫描，直接拼在外壳后面
    别的软件就找不到它。所以外面再套一层普通 ZIP：
    别人改后缀 `.zip` 就能先用任何解压软件解出里面那个 `data.7z`，
    再打开它输密码，两步都不需要本工具。
    """
    if not password:
        raise StegoError("7z 模式必须给密码")
    py7zr = _import_py7zr()
    src_p, out_p = Path(src), Path(out_path)
    entries = list(_iter_entries(src_p))
    files = [(arc, p) for arc, p in entries if p is not None]
    total = sum(p.stat().st_size for _, p in files) or 1
    root = src_p.name

    tmp7 = _make_temp_file(out_p.parent, ".7z")
    try:
        _emit(progress, 0, total)
        with py7zr.SevenZipFile(tmp7, "w", password=password,
                                header_encryption=True) as z:
            # 直接把真实目录写进去，条目名和源文件一致（解开后就是原样）
            z.writeall(src_p, arcname=root)
        size7 = tmp7.stat().st_size or 1
        with zipfile.ZipFile(out_p, "w") as zf:
            info = zipfile.ZipInfo(SEVEN_ZIP_ENTRY)
            info.compress_type = zipfile.ZIP_STORED      # 已压缩过，别再压一遍
            info.date_time = time.localtime()[:6]
            with open(tmp7, "rb") as fin, zf.open(info, "w", force_zip64=True) as fout:
                done = 0
                while True:
                    chunk = fin.read(CHUNK)
                    if not chunk:
                        break
                    fout.write(chunk)
                    done += len(chunk)
                    _emit(progress, done, size7)
    finally:
        tmp7.unlink(missing_ok=True)
    _emit(progress, total, total)
    return {"files": len(files), "raw_size": total}


def _zip_is_7z_wrapper(zf) -> bool:
    """判断这个 ZIP 是不是「7z 加密文件名」的套壳。

    判据：只有一个条目、名字是 `data.7z`、存储方式是不压缩、内容以 7z 签名开头。
    三条件同时成立时几乎不可能误判（用户自己藏一个无名的 data.7z 才会撞上，
    而那种情况解开也照样能得到原文件）。
    """
    names = [n for n in zf.namelist() if not n.endswith("/")]
    if names != [SEVEN_ZIP_ENTRY]:
        return False
    info = zf.getinfo(SEVEN_ZIP_ENTRY)
    if info.compress_type != zipfile.ZIP_STORED:
        return False
    try:
        with zf.open(SEVEN_ZIP_ENTRY) as f:
            return f.read(len(SEVEN_ZIP_SIG)) == SEVEN_ZIP_SIG
    except Exception:                       # noqa: BLE001
        return False


def _zip_entry_span(fp, zip_start: int, info) -> tuple:
    """算出 ZIP 条目数据在整个文件里的绝对区间（只支持 STORED，套壳就是这种情况）。"""
    fp.seek(zip_start + info.header_offset)
    local = fp.read(30)
    if len(local) < 30 or local[:4] != LOCAL_SIG:
        raise StegoError("读不到 ZIP 条目的本地头，文件可能被改动过。")
    n_name, n_extra = struct.unpack("<HH", local[26:30])
    data_start = zip_start + info.header_offset + 30 + n_name + n_extra
    return data_start, data_start + info.compress_size


def _read_7z_head(fp, start: int) -> Optional[dict]:
    fp.seek(start)
    rec = fp.read(Z7_HEAD_LEN)
    if len(rec) < Z7_HEAD_LEN or rec[:len(Z7_MAGIC)] != Z7_MAGIC:
        return None
    return {"plain_size": struct.unpack("<Q", rec[8:16])[0]}


def find_7z_span(fp, size: int) -> tuple:
    """从文件尾找 7z 块的尾标记，反推出 (start, end, header)。"""
    if size < Z7_HEAD_LEN + ENC_END_LEN:
        raise StegoError("文件太小，不可能是 7z 隐写文件")
    tail_start = max(0, size - TAIL_WINDOW)
    fp.seek(tail_start)
    tail = fp.read(size - tail_start)

    pos = tail.rfind(ENC_END_MAGIC)
    while pos != -1:
        end_pos = tail_start + pos
        data_end = end_pos + ENC_END_LEN
        if data_end <= size:
            plain_size = struct.unpack(
                "<Q", tail[pos + len(ENC_END_MAGIC):pos + len(ENC_END_MAGIC) + 8])[0]
            start = end_pos - plain_size - Z7_HEAD_LEN
            if start >= 0:
                hdr = _read_7z_head(fp, start)
                if hdr is not None and hdr["plain_size"] == plain_size:
                    return start, data_end, hdr
        pos = tail.rfind(ENC_END_MAGIC, 0, pos)

    raise StegoError("没在文件尾部找到 7z 加密块")


def extract_7z_reader(reader, password: str, target_dir: Path,
                      rename: bool, progress: Progress) -> list:
    """把（已经切好的）7z 数据流解开（需要密码，解不动就是密码错）。"""
    py7zr = _import_py7zr()
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        with py7zr.SevenZipFile(reader, "r", password=password) as z:
            names = [n for n in z.getnames()]
            for name in names:                     # 先挡掉 zip-slip 那种越界路径
                probe = (target_dir / name).resolve()
                if probe != target_dir and target_dir not in probe.parents:
                    raise StegoError(f"压缩包里有可疑路径，已拒绝解压：{name}")
            if rename:                             # 已有的同名文件先让开，别被覆盖掉
                for name in names:
                    p = target_dir / name
                    if p.is_file():
                        p.replace(_unique_path(p))
            z.extractall(path=target_dir)
    except StegoError:
        raise
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        low = text.lower()
        if "password" in low or "unknown field" in low or "crc" in low:
            raise StegoError("密码不对，解不开这个文件。") from exc
        raise StegoError(f"7z 解压失败：{exc}") from exc

    written: list = []
    for name in sorted(set(n for n in names if n and not n.endswith("/"))):
        p = target_dir / name
        if p.is_file():
            written.append(p)
    _emit(progress, 1, 1)
    return written


def extract_7z_payload(fp, start: int, end: int, password: str,
                       target_dir: Path, rename: bool,
                       progress: Progress) -> list:
    """解开旧版（v1.6.0）的裸 7z 块：头 16 字节 + 7z + 尾标记 18 字节。"""
    return extract_7z_reader(_SliceReader(fp, start + Z7_HEAD_LEN,
                                          end - ENC_END_LEN),
                             password, target_dir, rename, progress)


def zip_encryption_kind(zf: zipfile.ZipFile) -> str:
    """看这个 ZIP 用了哪种加密：'' / 'std' / 'aes'。"""
    aes = False
    plain_crypto = False
    for info in zf.infolist():
        if info.compress_type == AES_METHOD:
            aes = True
        elif info.flag_bits & 0x1:
            plain_crypto = True
    if aes:
        return ENC_MODE_AES
    if plain_crypto:
        return ENC_MODE_STD
    return ""


def encrypt_zip(zip_path: os.PathLike | str, out_path: os.PathLike | str,
                password: str, progress: Progress = None) -> dict:
    """把 ZIP 加密成 SBXCRYPT 块；块 = 头(89) + 密文 + 尾标记(18)。"""
    if not password:
        raise StegoError("密码不能为空")
    zip_p, out_p = Path(zip_path), Path(out_path)
    plain_size = zip_p.stat().st_size
    salt = secrets.token_bytes(_SALT_LEN)
    nonce = secrets.token_bytes(_NONCE_LEN)
    enc_key, mac_key = _derive_keys(password, salt)
    check = hmac.new(mac_key, b"sbx-pw-check", hashlib.sha256).digest()[:_CHECK_LEN]
    prefix = (ENC_MAGIC + bytes([ENC_VERSION]) + struct.pack("<Q", plain_size)
              + salt + nonce + check)
    tag_mac = hmac.new(mac_key, prefix, hashlib.sha256)

    counter = 0
    done = 0
    with open(zip_p, "rb") as src, open(out_p, "wb") as dst:
        dst.write(prefix)
        dst.write(b"\x00" * _TAG_LEN)          # 先占位，全部写完再回填
        while True:
            chunk = src.read(ENC_CHUNK)
            if not chunk:
                break
            cipher = _xor_bytes(chunk, _keystream(enc_key, nonce, counter, len(chunk)))
            counter += 1
            dst.write(cipher)
            tag_mac.update(cipher)
            done += len(chunk)
            _emit(progress, done, plain_size)
        dst.seek(len(prefix))
        dst.write(tag_mac.digest())
        dst.seek(0, 2)
        dst.write(ENC_END_MAGIC + struct.pack("<Q", plain_size))
    _emit(progress, 1, 1)
    return {"plain_size": plain_size, "enc_size": out_p.stat().st_size}


def _read_enc_header(fp, start: int) -> Optional[dict]:
    fp.seek(start)
    rec = fp.read(ENC_HEADER_LEN)
    if len(rec) < ENC_HEADER_LEN or rec[:len(ENC_MAGIC)] != ENC_MAGIC:
        return None
    if rec[len(ENC_MAGIC)] != ENC_VERSION:
        return None
    off = len(ENC_MAGIC) + 1
    plain_size = struct.unpack("<Q", rec[off:off + 8])[0]
    off += 8
    salt = rec[off:off + _SALT_LEN]
    off += _SALT_LEN
    nonce = rec[off:off + _NONCE_LEN]
    off += _NONCE_LEN
    check = rec[off:off + _CHECK_LEN]
    off += _CHECK_LEN
    tag = rec[off:off + _TAG_LEN]
    return {
        "plain_size": plain_size,
        "salt": salt,
        "nonce": nonce,
        "check": check,
        "tag": tag,
        "prefix": rec[:off],       # magic..check，正是签名要覆盖的头部字节
    }


def find_enc_span(fp, size: int) -> tuple:
    """从文件尾找加密块的终点标记，反推出整块区间，返回 (start, end, header)。"""
    if size < ENC_HEADER_LEN + ENC_END_LEN:
        raise StegoError("文件太小，不可能是加密后的隐写文件")
    tail_start = max(0, size - TAIL_WINDOW)
    fp.seek(tail_start)
    tail = fp.read(size - tail_start)

    pos = tail.rfind(ENC_END_MAGIC)
    while pos != -1:
        end_pos = tail_start + pos
        data_end = end_pos + ENC_END_LEN
        if data_end <= size:
            plain_size = struct.unpack("<Q", tail[pos + len(ENC_END_MAGIC):
                                                  pos + len(ENC_END_MAGIC) + 8])[0]
            start = end_pos - plain_size - ENC_HEADER_LEN
            if start >= 0:
                hdr = _read_enc_header(fp, start)
                if hdr is not None and hdr["plain_size"] == plain_size:
                    return start, data_end, hdr
        pos = tail.rfind(ENC_END_MAGIC, 0, pos)

    raise StegoError(
        "没在文件尾部找到加密块 —— 这不是本工具加密过的隐写文件，或者文件被截断了。"
    )


def decrypt_enc(fp, span: dict, out_zip: Path, password: str,
                progress: Progress = None) -> None:
    """把加密块解密成明文 ZIP 写到 out_zip；密码错/被篡改都会明确报错。"""
    hdr = span["header"]
    enc_key, mac_key = _derive_keys(password, hdr["salt"])

    check = hmac.new(mac_key, b"sbx-pw-check", hashlib.sha256).digest()[:_CHECK_LEN]
    if not hmac.compare_digest(check, hdr["check"]):
        raise StegoError("密码不对，解不开这个文件。")

    plain_size = hdr["plain_size"]
    tag_mac = hmac.new(mac_key, hdr["prefix"], hashlib.sha256)
    pos = span["start"] + ENC_HEADER_LEN
    remaining = plain_size
    counter = 0
    done = 0
    with open(out_zip, "wb") as dst:
        while remaining > 0:
            n = min(ENC_CHUNK, remaining)
            fp.seek(pos)
            cipher = fp.read(n)
            if len(cipher) != n:
                raise StegoError("加密数据不完整，文件可能被截断了。")
            dst.write(_xor_bytes(cipher, _keystream(enc_key, hdr["nonce"], counter, n)))
            tag_mac.update(cipher)
            counter += 1
            pos += n
            remaining -= n
            done += n
            _emit(progress, done, plain_size)
    if not hmac.compare_digest(tag_mac.digest(), hdr["tag"]):
        raise StegoError("数据校验失败：文件被改动过，或者不是完整的加密块。")
    _emit(progress, 1, 1)


def locate_payload(fp, size: int) -> dict:
    """定位隐藏数据：优先当普通 ZIP，其次 7z 块，最后旧式加密块。"""
    try:
        start, end = find_zip_span(fp, size)
        return {"kind": "zip", "start": start, "end": end, "header": None}
    except StegoError:
        pass
    try:
        start, end, hdr = find_7z_span(fp, size)
        return {"kind": "7z", "start": start, "end": end, "header": hdr}
    except StegoError:
        pass
    try:
        start, end, hdr = find_enc_span(fp, size)
        return {"kind": "enc", "start": start, "end": end, "header": hdr}
    except StegoError:
        raise StegoError(
            "没在文件尾部找到隐藏数据（ZIP 目录记录、7z 块、加密块都没有）—— "
            "这不是本工具生成的隐写文件，或者文件在传输中被截断了。"
        ) from None


# --------------------------------------------------------------------------- #
# 拼接：外壳 + ZIP
# --------------------------------------------------------------------------- #
def _append_bytes(cover: Path, payload: Path, out: Path, progress: Progress) -> None:
    cover_size = cover.stat().st_size
    payload_size = payload.stat().st_size
    total = cover_size + payload_size
    done = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(cover, "rb") as src_fp, open(payload, "rb") as pay_fp, open(out, "wb") as dst_fp:
        for fp in (src_fp, pay_fp):
            while True:
                chunk = fp.read(CHUNK)
                if not chunk:
                    break
                dst_fp.write(chunk)
                done += len(chunk)
                _emit(progress, done, total)


def hide(src: os.PathLike | str, cover: os.PathLike | str,
         out: os.PathLike | str | None = None,
         progress: Progress = None,
         password: str | None = None,
         enc_mode: str = ENC_MODE_STD) -> dict:
    """把 src 隐写进外壳 cover，输出到 out。"""
    _trace("hide 开始")
    src_p = Path(src).expanduser()
    _trace("hide expanduser(src) 完成")
    src_p = src_p.resolve()
    _trace(f"hide resolve(src) -> {src_p}")
    cover_p = Path(cover).expanduser()
    _trace("hide expanduser(cover) 完成")
    cover_p = cover_p.resolve()
    _trace(f"hide resolve(cover) -> {cover_p}")
    if not src_p.exists():
        raise StegoError(f"找不到要隐藏的内容：{src_p}")
    if not cover_p.is_file():
        raise StegoError(f"找不到外壳文件：{cover_p}")
    # 外壳格式不设限：隐写就是往文件末尾接一段 ZIP，任何文件都能当外壳。
    # kind 只用于显示标签（视频/图片/空），不再拦截。
    kind = media_kind(cover_p)
    out_p = Path(out).expanduser().resolve() if out else default_output(src_p, cover_p)
    if out_p in (cover_p, src_p):
        raise StegoError("输出文件不能和「隐藏文件」或「外壳」相同。")
    if out_p.suffix.lower() != cover_p.suffix.lower():
        out_p = out_p.with_suffix(cover_p.suffix.lower())

    # 先确认输出目录真的能写：被安全软件保护时，宁可这里立刻报错，
    # 也不要卡在「创建临时文件 / 写成品」那一步让用户干等。
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fallback_note = ""
    try:
        _check_writable(out_p.parent)
    except StegoError as exc:
        alt = _pick_writable_fallback()
        if alt is None:
            raise StegoError(str(exc) + _fallback_detail()) from exc
        fallback_note = (
            f"{out_p.parent} 写不进去（多半是 Windows 的「受控文件夹访问」"
            f"把它保护起来了），已改存到 {alt}。"
        )
        out_p = alt / out_p.name
        out_p.parent.mkdir(parents=True, exist_ok=True)
    # 暂存的 ZIP / 加密块优先放系统临时目录，处理完立刻删除
    try:
        need_bytes = src_p.stat().st_size if src_p.is_file() else 0
    except OSError:
        need_bytes = 0
    zip_path = _make_temp_file(out_p.parent, ".zip", need_bytes)
    enc_path: Optional[Path] = None
    try:
        if password and enc_mode == ENC_MODE_7Z:
            # 7z + 加密文件名：连“里面有哪些文件”都不给看
            zip_info = build_7z_payload(src_p, zip_path, password,
                                        _scale_progress(progress, 0, 55))
            payload = zip_path
            cut = 55
        elif password and enc_mode in (ENC_MODE_STD, ENC_MODE_AES):
            # 一步就写出「现成的加密 ZIP」——改后缀就能用任何解压软件打开
            zip_info = build_encrypted_zip(src_p, zip_path, password, enc_mode,
                                           _scale_progress(progress, 0, 55))
            payload = zip_path
            cut = 55
        else:
            cut = 35 if password else 50
            zip_info = build_zip(src_p, zip_path, _scale_progress(progress, 0, cut))
            payload = zip_path
            if password:                                # 旧式 SBXCRYPT 加密块
                enc_path = _make_temp_file(out_p.parent, ".sbx")
                encrypt_zip(zip_path, enc_path, password, _scale_progress(progress, 35, 55))
                payload = enc_path
                cut = 55
        _append_bytes(cover_p, payload, out_p, _scale_progress(progress, cut, 100))
        payload_size = payload.stat().st_size
    finally:
        zip_path.unlink(missing_ok=True)
        if enc_path is not None:
            enc_path.unlink(missing_ok=True)

    out_size = out_p.stat().st_size
    cover_size = cover_p.stat().st_size
    ratio = out_size / cover_size if cover_size else 0.0
    warning = ""
    if ratio > 1.6:
        warning = (
            f"外壳只有 {human_size(cover_size)}，而隐写后变成 {human_size(out_size)}，"
            "体积明显偏大容易引人怀疑；建议换一个更大/更长的外壳。"
        )
    if fallback_note:
        warning = (warning + "\n" if warning else "") + fallback_note
    return {
        "src": src_p,
        "cover": cover_p,
        "cover_kind": kind,
        "cover_size": cover_size,
        "out": out_p,
        "files": zip_info["files"],
        "raw_size": zip_info["raw_size"],
        "zip_size": payload_size,
        "out_size": out_size,
        "ratio": ratio,
        "warning": warning,
        "encrypted": bool(password),
        "enc_mode": (enc_mode if password else ""),
    }


# --------------------------------------------------------------------------- #
# 解除隐写：从尾部找出 ZIP 的起止偏移
# --------------------------------------------------------------------------- #
def _looks_like_archive(fp, offset: int) -> bool:
    if offset < 0:
        return False
    fp.seek(offset)
    try:
        head = fp.read(4)
    except OSError:
        return False
    return head in ARCHIVE_SIGS


def _try_eocd(fp, abs_pos: int, size: int, tail: bytes, tail_start: int) -> Optional[tuple]:
    """校验 abs_pos 处的 EOCD 记录是否自洽，自洽则返回 (zip 起点, zip 终点)。"""
    if abs_pos + 22 > size:
        return None
    fp.seek(abs_pos)
    rec = fp.read(22)
    if len(rec) < 22 or rec[:4] != EOCD_SIG:
        return None
    cd_size, cd_offset, comment_len = struct.unpack("<IIH", rec[12:22])
    end = abs_pos + 22 + comment_len
    if end > size:
        return None

    if cd_size == 0xFFFFFFFF or cd_offset == 0xFFFFFFFF:
        # ZIP64：EOCD 前面有 locator + zip64 EOCD，用它们互相验证起点
        loc_pos = abs_pos - 20
        if loc_pos >= 0:
            fp.seek(loc_pos)
            loc = fp.read(20)
            if len(loc) == 20 and loc[:4] == Z64_LOCATOR_SIG:
                z64_off = struct.unpack("<Q", loc[8:16])[0]
                idx = tail.rfind(Z64_EOCD_SIG, 0, abs_pos - tail_start)
                if idx != -1:
                    z64_pos = tail_start + idx
                    start = z64_pos - z64_off
                    if _looks_like_archive(fp, start):
                        return start, end
        return None

    start = abs_pos - cd_size - cd_offset
    if start < 0:
        return None
    if not _looks_like_archive(fp, start):
        return None
    return start, end


def find_zip_span(fp, size: int) -> tuple:
    """在已打开的文件对象里定位 ZIP 区间，返回 (start, end)。"""
    if size < 22:
        raise StegoError("文件太小，不可能是本工具生成的隐写文件")
    tail_start = max(0, size - TAIL_WINDOW)
    fp.seek(tail_start)
    tail = fp.read(size - tail_start)

    pos = tail.rfind(EOCD_SIG)
    while pos != -1:
        span = _try_eocd(fp, tail_start + pos, size, tail, tail_start)
        if span is not None:
            return span
        pos = tail.rfind(EOCD_SIG, 0, pos)

    raise StegoError(
        "没在文件尾部找到 ZIP 目录记录 —— 这不是本工具生成的隐写文件，"
        "或者文件在传输中被截断了。"
    )


class _SliceReader(io.RawIOBase):
    """把一个文件对象里的 [start, end) 区间包装成只读文件，供 zipfile / py7zr 直接读取。

    这样解除隐写时不需要把压缩包先拷成临时文件，几 GB 的隐写文件也能立刻开始解压。
    继承 io.RawIOBase 是为了过 py7zr 的 `isinstance(file, io.IOBase)` 检查。
    """

    def __init__(self, fp, start: int, end: int) -> None:
        super().__init__()
        self._fp = fp
        self._start = start
        self._end = end
        self._pos = 0

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            self._pos = offset
        elif whence == 1:
            self._pos += offset
        elif whence == 2:
            self._pos = (self._end - self._start) + offset
        else:
            raise ValueError(f"文件读取位置不对（whence={whence}）")
        self._pos = max(0, self._pos)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def read(self, n: int = -1) -> bytes:
        available = self._end - self._start - self._pos
        if n is None or n < 0:
            n = available
        n = min(n, available)
        if n <= 0:
            return b""
        self._fp.seek(self._start + self._pos)
        data = self._fp.read(n)
        self._pos += len(data)
        return data

    def readinto(self, buf) -> int:
        data = self.read(len(buf))
        buf[:len(data)] = data
        return len(data)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for i in range(1, 10000):
        candidate = path.with_name(f"{stem} ({i}){suffix}")
        if not candidate.exists():
            return candidate
    raise StegoError(f"同名文件太多，无法生成新文件名：{path}")


def _safe_extract(zf: zipfile.ZipFile, out_dir: Path, rename: bool,
                  progress: Progress = None) -> list:
    """解压并防御 zip-slip（拒绝绝对路径 / .. / 逃出目标目录的条目）。"""
    root = out_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    members = [m for m in zf.infolist() if "__MACOSX" not in m.filename]
    total = sum(m.file_size for m in members if not m.filename.endswith("/")) or 1
    done = 0
    written: list = []
    for info in members:
        name = info.filename.replace("\\", "/").lstrip("/")
        if not name:
            continue
        target = (root / name)
        try:
            resolved = target.resolve()
        except OSError:
            resolved = target
        if resolved != root and root not in resolved.parents:
            raise StegoError(f"压缩包内含不安全路径，已中止：{info.filename}")
        if name.endswith("/"):
            resolved.mkdir(parents=True, exist_ok=True)
            continue
        resolved.parent.mkdir(parents=True, exist_ok=True)
        final = _unique_path(resolved) if rename else resolved
        with zf.open(info) as src_fp, open(final, "wb") as dst_fp:
            shutil.copyfileobj(src_fp, dst_fp, CHUNK)
        written.append(final)
        done += info.file_size
        _emit(progress, done, total)
    _emit(progress, 1, 1)
    return written


def reveal(stego: os.PathLike | str, out_dir: os.PathLike | str | None = None,
           rename: bool = True, progress: Progress = None,
           password: str | None = None) -> dict:
    """从隐写文件里取出隐藏内容（如果是加密块，必须先给对密码）。"""
    stego_p = Path(stego).expanduser().resolve()
    if not stego_p.is_file():
        raise StegoError(f"找不到隐写文件：{stego_p}")
    size = stego_p.stat().st_size
    target_dir = Path(out_dir).expanduser().resolve() if out_dir else stego_p.parent

    # 提取目录被系统保护时，自动换个能写的地方，而不是直接失败
    fallback_note = ""
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        _check_writable(target_dir)
    except StegoError as exc:
        alt = _pick_writable_fallback()
        if alt is None:
            raise StegoError(str(exc) + _fallback_detail()) from exc
        fallback_note = (
            f"{target_dir} 写不进去（多半是 Windows 的「受控文件夹访问」"
            f"把它保护起来了），已改存到 {alt}。"
        )
        target_dir = alt
        target_dir.mkdir(parents=True, exist_ok=True)

    enc_kind = ""
    with open(stego_p, "rb") as fp:
        span = locate_payload(fp, size)
        start, end = span["start"], span["end"]
        if span["kind"] == "7z":
            enc_kind = ENC_MODE_7Z
            if not password:
                raise StegoError(
                    "这个隐写文件用密码加密过（连文件名都锁住了），"
                    "请先填写密码再提取。"
                )
            written = extract_7z_payload(fp, start, end, password, target_dir,
                                         rename, progress)
        elif span["kind"] == "enc":
            enc_kind = ENC_MODE_LEGACY
            if not password:
                raise StegoError(
                    "这个隐写文件是加密的，请先填写密码再提取。"
                )
            target_dir.mkdir(parents=True, exist_ok=True)
            tmp_zip = _make_temp_file(target_dir, ".zip")
            try:
                decrypt_enc(fp, span, tmp_zip, password,
                            _scale_progress(progress, 0, 60))
                with open(tmp_zip, "rb") as zfp:
                    try:
                        with zipfile.ZipFile(zfp) as zf:
                            written = _safe_extract(zf, target_dir, rename,
                                                    _scale_progress(progress, 60, 100))
                    except zipfile.BadZipFile as exc:
                        raise StegoError(f"解开后的数据不是有效的 ZIP：{exc}") from exc
            finally:
                tmp_zip.unlink(missing_ok=True)
        else:
            try:
                with zipfile.ZipFile(_SliceReader(fp, start, end)) as zf:
                    if _zip_is_7z_wrapper(zf):
                        enc_kind = ENC_MODE_7Z
                        if not password:
                            raise StegoError(
                                "这个隐写文件用密码加密过（连文件名都锁住了），"
                                "请先填写密码再提取。"
                            )
                        d_start, d_end = _zip_entry_span(
                            fp, start, zf.getinfo(SEVEN_ZIP_ENTRY))
                        written = extract_7z_reader(
                            _SliceReader(fp, d_start, d_end), password,
                            target_dir, rename, progress)
                    else:
                        enc_kind = zip_encryption_kind(zf)
                        if enc_kind and not password:
                            raise StegoError(
                                "这个隐写文件用密码加密过，请先填写密码再提取。"
                            )
                        written = _extract_zip_payload(
                            fp, start, end, enc_kind, password,
                            target_dir, rename, progress)
            except zipfile.BadZipFile as exc:
                raise StegoError(f"切出来的数据不是有效的 ZIP：{exc}") from exc

    return {
        "stego": stego_p,
        "zip_start": start,
        "zip_end": end,
        "zip_size": end - start,
        "trailing": size - end,
        "out_dir": target_dir,
        "files": written,
        "encrypted": bool(enc_kind),
        "enc_mode": enc_kind,
        "warning": fallback_note,
    }


def _extract_zip_payload(fp, start: int, end: int, mode: str, password: str | None,
                         target_dir: Path, rename: bool,
                         progress: Progress) -> list:
    """按加密方式打开切片里的 ZIP 并解压（std / aes / 无加密）。"""
    if mode == ENC_MODE_AES:
        opener = _import_pyzipper().AESZipFile
    else:
        opener = zipfile.ZipFile
    try:
        with opener(_SliceReader(fp, start, end)) as zf:
            if mode:
                zf.setpassword((password or "").encode("utf-8"))
            return _safe_extract(zf, target_dir, rename, progress)
    except RuntimeError as exc:
        text = str(exc)
        if "password" in text.lower():
            raise StegoError("密码不对，解不开这个文件。") from exc
        raise StegoError(f"解压失败：{exc}") from exc
    except NotImplementedError as exc:
        raise StegoError(
            "这个压缩包用了一种当前环境不支持的加密方式，"
            "请用打包版 FiTools打开，或先装好 pyzipper。"
        ) from exc
    except zipfile.BadZipFile as exc:
        raise StegoError(f"解压时数据损坏了：{exc}") from exc


def inspect(stego: os.PathLike | str, password: str | None = None) -> dict:
    """只看不动：判断是不是隐写文件，压缩包里有什么，尾部有没有被改过哈希。"""
    _trace("inspect 开始")
    stego_p = Path(stego).expanduser()
    _trace("inspect expanduser 完成")
    stego_p = stego_p.resolve()
    _trace(f"inspect resolve 完成 -> {stego_p}")
    size = stego_p.stat().st_size
    _trace(f"inspect stat 完成 size={size}")
    with open(stego_p, "rb") as fp:
        _trace("inspect open 完成")
        span = locate_payload(fp, size)
        _trace(f"inspect locate_payload 完成 kind={span['kind']}")
        start, end = span["start"], span["end"]
        fp.seek(start)
        head = fp.read(8)
        names: list = []
        enc_kind = ""
        if span["kind"] == "7z":
            enc_kind = ENC_MODE_7Z
            if password:
                py7zr = _import_py7zr()
                reader = _SliceReader(fp, start + Z7_HEAD_LEN, end - ENC_END_LEN)
                try:
                    with py7zr.SevenZipFile(reader, "r", password=password) as z:
                        names = z.getnames()
                except Exception as exc:  # noqa: BLE001
                    low = str(exc).lower()
                    if "password" in low or "unknown field" in low or "crc" in low:
                        raise StegoError("密码不对，解不开这个文件。") from exc
                    raise StegoError(f"读 7z 失败：{exc}") from exc
        elif span["kind"] == "zip":
            try:
                with zipfile.ZipFile(_SliceReader(fp, start, end)) as zf:
                    if _zip_is_7z_wrapper(zf):
                        enc_kind = ENC_MODE_7Z
                        if password:
                            py7zr = _import_py7zr()
                            try:
                                d_start, d_end = _zip_entry_span(
                                    fp, start, zf.getinfo(SEVEN_ZIP_ENTRY))
                            except StegoError:
                                d_start, d_end = start + Z7_HEAD_LEN, end - ENC_END_LEN
                            try:
                                with py7zr.SevenZipFile(
                                        _SliceReader(fp, d_start, d_end),
                                        "r", password=password) as z:
                                    names = z.getnames()
                            except Exception as exc:  # noqa: BLE001
                                low = str(exc).lower()
                                if ("password" in low or "unknown field" in low
                                        or "crc" in low):
                                    raise StegoError("密码不对，解不开这个文件。") from exc
                                raise StegoError(f"读 7z 失败：{exc}") from exc
                    else:
                        enc_kind = zip_encryption_kind(zf)
                        if not enc_kind:
                            names = zf.namelist()
                        elif password and enc_kind == ENC_MODE_STD:
                            zf.setpassword(password.encode("utf-8"))
                            names = zf.namelist()
            except zipfile.BadZipFile as exc:
                raise StegoError(f"切出来的数据不是有效的 ZIP：{exc}") from exc
            if password and enc_kind == ENC_MODE_AES:
                pyzipper = _import_pyzipper()
                try:
                    with pyzipper.AESZipFile(_SliceReader(fp, start, end)) as zf:
                        zf.setpassword(password.encode("utf-8"))
                        names = zf.namelist()
                except Exception as exc:
                    raise StegoError("密码不对，解不开这个文件。") from exc
        else:
            enc_kind = ENC_MODE_LEGACY
            if password:
                tmp_zip = _make_temp_file(stego_p.parent, ".zip")
                try:
                    decrypt_enc(fp, span, tmp_zip, password)
                    with open(tmp_zip, "rb") as zfp, zipfile.ZipFile(zfp) as zf:
                        names = zf.namelist()
                finally:
                    tmp_zip.unlink(missing_ok=True)
    return {
        "size": size,
        "zip_start": start,
        "zip_end": end,
        "zip_size": end - start,
        "trailing": size - end,
        "entries": names,
        "ext": stego_p.suffix.lower(),
        "kind": media_kind(stego_p),
        "head": head,
        "encrypted": bool(enc_kind),
        "enc_mode": enc_kind,
        "plain_size": (span["header"]["plain_size"]
                       if span["kind"] in ("enc", "7z") else end - start),
    }


# --------------------------------------------------------------------------- #
# 多面体（面列表）：把几个现成文件缝成一个，改后缀就能分别当图片 / 视频 / PDF /
# 网页 / 音频 / 压缩包打开
#
# 和「隐写」的区别：隐写是把东西藏起来（外观只有一个身份），多面体是把每个身份
# 都大大方方摆出来 —— 双击是图，改 .pdf 是文档，改 .zip 是压缩包。
# 能这么做是因为各格式的解析器都只看自己关心的那几个字节：
#   · JPEG / PNG 解码器读到结束标记（EOI / IEND）就停，后面的字节根本不看；
#   · PDF 阅读器按 xref 里的绝对偏移找正文，PDF 阅读器都容忍文件头不在 0 偏移
#     （但 2023-08 之后的 Adobe Acrobat 是例外，它强制要求 %PDF- 在第 0 字节）；
#   · ZIP 解压器从文件尾向前找 EOCD 目录记录，前面有多少东西它不管。
# 所以这里的做法是：外壳（图 / 网页）照旧放前面，把 PDF 的头塞进外壳自己的
# 「可忽略区域」（JPEG 的 COM 段、PNG 的 tEXt 块、HTML 的注释），PDF 正文接在外壳
# 后面，ZIP 再追加到最后，并在末尾补一份 startxref —— 这样 PDF 阅读器从文件尾
# 也能一眼找到 xref，不会被中间那坨 ZIP 数据挡路。
# --------------------------------------------------------------------------- #

# 主身份：谁站在文件第 0 字节。
#   · 图片/网页：双击就是图或网页，PDF 头只能塞进外壳注释里 ——
#     2023-08 之后 Acrobat 与 Edge 都不认这种 PDF 了。
#   · PDF：PDF 站最前，Acrobat / Edge 都能开；代价是没有「双击看图」这个身份。
POLY_MAIN_IMAGE = "图片 / 网页（双击就打开）"
POLY_MAIN_PDF = "PDF（Acrobat / Edge 都能打开）"
POLY_MAIN_LABELS = (POLY_MAIN_IMAGE, POLY_MAIN_PDF)
# 下拉框里放不下长说明，界面用这套短标签（值与上面等价）
POLY_MAIN_SHORT = {
    POLY_MAIN_IMAGE: "图片 / 网页打头",
    POLY_MAIN_PDF: "PDF 打头",
}




_PNG_SIG = b"\x89PNG\r\n\x1a\n"








MP4_PAD = 256   # 前导长度：0x00000100，既像 MPEG-TS 开头，又是个合法的 box 长度

_MP4_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf"}


def _mp4_patch_stco(buf: bytearray, start: int, end: int, delta: int) -> int:
    """把 buf[start:end] 里所有 stco / co64 的 chunk 偏移加上 delta，返回改了几条。"""
    patched = 0
    pos = start
    while pos + 8 <= end:
        size = struct.unpack(">I", buf[pos:pos + 4])[0]
        kind = bytes(buf[pos + 4:pos + 8])
        header = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = struct.unpack(">Q", buf[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            break
        if kind in _MP4_CONTAINERS:
            patched += _mp4_patch_stco(buf, pos + header, pos + size, delta)
        elif kind in (b"stco", b"co64"):
            if pos + header + 8 > pos + size:
                pos += size
                continue
            count = struct.unpack(">I", buf[pos + header + 4:pos + header + 8])[0]
            base = pos + header + 8
            width = 4 if kind == b"stco" else 8
            if base + count * width <= pos + size:
                for i in range(count):
                    at = base + i * width
                    if width == 4:
                        old = struct.unpack(">I", buf[at:at + 4])[0]
                        buf[at:at + 4] = struct.pack(">I", old + delta)
                    else:
                        old = struct.unpack(">Q", buf[at:at + 8])[0]
                        buf[at:at + 8] = struct.pack(">Q", old + delta)
                patched += count
        pos += size
    return patched


def _mp4_find_moov(fp, size: int) -> Optional[tuple]:
    """在 MP4 里找 moov，返回 (起始, 长度)；没有就 None。"""
    pos = 0
    while pos + 8 <= size:
        fp.seek(pos)
        head = fp.read(16)
        if len(head) < 8:
            break
        bsize = struct.unpack(">I", head[:4])[0]
        kind = head[4:8]
        if bsize == 1:
            if len(head) < 16:
                break
            bsize = struct.unpack(">Q", head[8:16])[0]
        elif bsize == 0:
            bsize = size - pos
        if bsize < 8 or pos + bsize > size:
            break
        if kind == b"moov":
            return pos, bsize
        pos += bsize
    return None




def _mp4_copy(fp_in, fp_out, delta: int, progress, done: int, total: int) -> int:
    """把 MP4 原样拷到输出，顺手把 moov 里的 chunk 偏移整体挪 delta。"""
    size = os.fstat(fp_in.fileno()).st_size
    span = _mp4_find_moov(fp_in, size)
    fp_in.seek(0)
    if span is None:
        while True:
            chunk = fp_in.read(CHUNK)
            if not chunk:
                break
            fp_out.write(chunk)
            done += len(chunk)
            _emit(progress, done, total)
        return done
    start, length = span
    left = start
    while left > 0:
        chunk = fp_in.read(min(CHUNK, left))
        if not chunk:
            break
        fp_out.write(chunk)
        done += len(chunk)
        left -= len(chunk)
        _emit(progress, done, total)
    moov = bytearray(fp_in.read(length))
    _mp4_patch_stco(moov, 0, len(moov), delta)
    fp_out.write(moov)
    done += len(moov)
    _emit(progress, done, total)
    while True:
        chunk = fp_in.read(CHUNK)
        if not chunk:
            break
        fp_out.write(chunk)
        done += len(chunk)
        _emit(progress, done, total)
    return done




def _pdf_escape(text: str) -> str:
    """PDF 文本串转义；顺手把非 ASCII 换成 ?（Helvetica 不带中文字形）。"""
    out = []
    for ch in text:
        code = ord(ch)
        if ch in "\\()":
            out.append("\\" + ch)
        elif 32 <= code < 127:
            out.append(ch)
        else:
            out.append("?")
    return "".join(out)



















def _relocate_zip(zip_path: Path, delta: int) -> bool:
    """把 zip 里的偏移量从「相对压缩包开头」改成「相对整个文件开头」。

    Windows 资源管理器和 Expand-Archive 会把中央目录里的这些偏移直接当成文件内的
    绝对位置，带着前置数据（图片 / PDF）的 zip 在它们眼里就是空的。
    改成绝对偏移之后：Windows 能解；7-Zip / WinRAR / Python 的 zipfile / unzip
    会先算「前面有多少前缀数据」，而我们恰好已经把这段加进去了，它们算出来是 0，
    于是照着绝对偏移读，一样对。

    只改数值、不改长度，所以临时 zip 就地修改即可。返回 False 表示没敢动
    （结构不认识 / ZIP64 元数据超出 32 位），调用方就不用管。
    """
    try:
        size = zip_path.stat().st_size
        with open(zip_path, "rb+") as fp:
            tail_len = min(size, 22 + 65535)
            fp.seek(size - tail_len)
            tail = fp.read()
            idx = tail.rfind(EOCD_SIG)
            if idx < 0 or idx + 22 > len(tail):
                return False
            if tail[idx + 4:idx + 6] != b"\x00\x00":      # 分卷 zip，不处理
                return False
            eocd_pos = size - tail_len + idx
            cd_size = struct.unpack("<I", tail[idx + 12:idx + 16])[0]
            cd_off = struct.unpack("<I", tail[idx + 16:idx + 20])[0]
            zip64 = cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF

            if zip64:
                if eocd_pos < 20:
                    return False
                fp.seek(eocd_pos - 20)
                locator = bytearray(fp.read(20))
                if locator[:4] != Z64_LOCATOR_SIG:
                    return False
                z64_pos = struct.unpack("<Q", locator[8:16])[0]
                fp.seek(z64_pos)
                z64 = bytearray(fp.read(56))
                if z64[:4] != Z64_EOCD_SIG:
                    return False
                cd_size = struct.unpack("<Q", z64[40:48])[0]
                cd_off = struct.unpack("<Q", z64[48:56])[0]
                struct.pack_into("<Q", z64, 48, cd_off + delta)
                fp.seek(z64_pos)
                fp.write(z64)
                struct.pack_into("<Q", locator, 8, z64_pos + delta)
                fp.seek(eocd_pos - 20)
                fp.write(locator)
            else:
                if cd_off + delta > 0xFFFFFFFE:
                    return False
                fp.seek(eocd_pos + 16)
                fp.write(struct.pack("<I", cd_off + delta))

            # 中央目录整块读进来改，改坏了还能整体还原（在这里直接放弃）
            fp.seek(cd_off)
            central = bytearray(fp.read(cd_size))
            if len(central) != cd_size:
                return False
            pos = 0
            while pos + 46 <= cd_size:
                if central[pos:pos + 4] != CEN_SIG:
                    return False
                name_len = struct.unpack("<H", central[pos + 28:pos + 30])[0]
                extra_len = struct.unpack("<H", central[pos + 30:pos + 32])[0]
                comment_len = struct.unpack("<H", central[pos + 32:pos + 34])[0]
                local_off = struct.unpack("<I", central[pos + 42:pos + 46])[0]
                if local_off == 0xFFFFFFFF:      # 真正的 ZIP64 偏移，先不动
                    return False
                struct.pack_into("<I", central, pos + 42, local_off + delta)
                pos += 46 + name_len + extra_len + comment_len
            if pos != cd_size:
                return False
            fp.seek(cd_off)
            fp.write(central)
            return True
    except (OSError, struct.error):
        return False




# --------------------------------------------------------------------------- #
# 「面」列表：用户自己决定成品有几个面
# --------------------------------------------------------------------------- #
# 参考样例 meow.pdf 就是这么做的：一个文件同时是 PDF、PNG、HTML。
# 用户往里放几个文件，工具负责把它们缝成一个——第一个是双击打开的主身份，
# 后面每多一个文件就多一个「换后缀就能当」的面。
#
# 能接在同一条字节流上的前提：
#   · 自带结束标记 / 解析器接受尾部多余数据 —— png jpeg gif bmp pdf mp3 wav flac html
#   · 压缩包必须占文件末尾（解压软件从尾往前扫 EOCD）
#   · mp4 不能当「被追加」的那一方，它当前面那个时要把 stco 挪一遍（_mp4_copy）
FACE_ORDER = {
    "pdf": 10, "mp3": 20, "wav": 20, "flac": 20,
    "png": 30, "jpeg": 30, "gif": 30, "bmp": 30,
    "html": 40, "mhtml": 42, "other": 50, "zip": 99,
}
# mp4 打头时垫的 free box：让第 0 字节不是 ftyp，骗过内容嗅探
# 这些格式要从第 0 字节开始读，排在别的数据后面就打不开了
STRICT_FACE_KINDS = {"png", "jpeg", "gif", "bmp", "mp4", "mhtml"}
FACE_LABEL = {
    "png": "PNG 图片", "jpeg": "JPEG 图片", "gif": "GIF 图片", "bmp": "BMP 图片",
    "pdf": "PDF 文档", "mp3": "MP3 音频", "wav": "WAV 音频", "flac": "FLAC 音频",
    "html": "网页", "mhtml": "MHTML 网页", "mp4": "MP4 视频", "zip": "压缩包",
    "other": "未知格式",
}


def _face_kind(path: Path) -> str:
    """按魔数认格式（不信后缀，后缀是给人看的）。"""
    try:
        with open(path, "rb") as fp:
            head = fp.read(4096)
    except OSError:
        return "other"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"BM"):
        return "bmp"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head[:4] == b"PK\x03\x04" or head[:4] == b"PK\x05\x06":
        return "zip"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"fLaC"):
        return "flac"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "mp4"
    low = head.lower()
    if head.startswith((b"From:", b"MIME-Version:", b"Content-Type: multipart/related",
                        b"Content-Type: Multipart/Related")):
        return "mhtml"
    if b"<!doctype html" in low or b"<html" in low:
        return "html"
    return "other"


def _ico_png_thumb(path: Path) -> bytes:
    """把整张图原样转成 PNG，当 ICO 目录项指向的「图标本体」。

    ICO 的宽高字段只有一个字节（0 代表 256），按理超过 256 就没法表达。
    但实测：字段填 0、数据放一张 1920×1080 的 PNG，Windows 图片查看器
    照样按 PNG 自己的 IHDR 显示原尺寸——它信数据、不信目录项。
    所以这里不缩图，直接存原图。
    """
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGBA")
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


def _ico_head(png_len: int, png_off: int) -> bytes:
    """256 字节的文件头，同时是两个格式的合法开头。

    mp4 读前 8 字节：size=256、type=01 00 00 00（不认识的 box）→ 整块跳过，
    于是从第 256 字节的 ftyp 正常往下走。
    Windows 的图片查看器读前 22 字节：合法的 ICO 目录，指向文件后面那段 PNG。
    """
    head = bytearray(256)
    head[0:6] = struct.pack("<HHH", 0, 1, 1)
    head[6:22] = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, png_len, png_off)
    return bytes(head)


def build_faces(files: list, out: os.PathLike | str | None = None,
                progress: Progress = None) -> dict:
    """把用户挑的几个文件缝成一个：第一个是主身份，其余每个都多一个面。

    返回 dict：out / faces（每个面的说明）/ main_kind / warnings。
    """
    faces = [Path(f).expanduser().resolve() for f in files if str(f or "").strip()]
    if len(faces) < 2:
        raise StegoError("至少要放两个文件：第一个是双击打开的主身份，后面每多一个就多一个面。")
    for path in faces:
        if not path.is_file():
            raise StegoError(f"找不到文件：{path}")

    kinds = [_face_kind(path) for path in faces]
    main_p, main_kind = faces[0], kinds[0]
    if main_kind == "zip":
        raise StegoError("压缩包只能放在最后，不能当主身份（它得占文件末尾）。")

    zip_paths = [p for p, k in zip(faces, kinds) if k == "zip"]
    if len(zip_paths) > 1:
        raise StegoError("只能放一个压缩包——它必须占文件末尾，第二个会被盖住。")

    rest = [(p, k) for p, k in zip(faces[1:], kinds[1:])]
    rest.sort(key=lambda item: FACE_ORDER.get(item[1], 50))

    out_p = (Path(out).expanduser().resolve() if out
             else main_p.with_name(f"{main_p.stem}_polyhedron{main_p.suffix}"))
    if out_p.suffix.lower() != main_p.suffix.lower():
        out_p = out_p.with_suffix(main_p.suffix.lower())
    if out_p in faces:
        raise StegoError("输出文件不能和任何一个面相同。")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    _check_writable(out_p.parent)

    # 压缩包单独拎出来：要重定位偏移，而且得复制一份再改，
    # 不能原地动用户自己的文件。
    tail_zip = zip_paths[0] if zip_paths else None
    rest = [(p, k) for p, k in rest if k != "zip"]

    warnings: list = []
    total = main_p.stat().st_size + sum(p.stat().st_size for p, _ in rest)
    if tail_zip is not None:
        total += tail_zip.stat().st_size
    done = 0
    # mp4 打头时，如果后面还放了张图，可以一次性做成「双身份」：
    # 前 256 字节能被 mp4 当未知 box 跳过，也能被图片查看器当 ICO 目录读。
    icon_png = None
    icon_face = None
    if main_kind == "mp4":
        for item in rest:
            if item[1] in ("png", "jpeg", "gif", "bmp"):
                icon_face = item
                break
        if icon_face is not None:
            rest.remove(icon_face)
            try:
                icon_png = _ico_png_thumb(icon_face[0])
            except Exception:  # noqa: BLE001
                icon_png = None
                rest.append(icon_face)
                icon_face = None

    temp_zip = None
    # 什么时候给 mp4 垫 256 字节头：
    #   ① 有图要当双身份——本来就靠这 256 字节让图片查看器认成 ICO；
    #   ② 后面有 PDF——第 0 字节一旦是 ftyp，浏览器就把它当视频，不再往下找 %PDF-。
    # 其它情况（mp4+zip、mp4+mp3 之类）不垫，双击照旧直接进播放器。
    # 压缩包另有尾部位，不影响后缀识别；除它之外只要后面还有面，就得让
    # 第 0 字节不是 ftyp —— 否则系统按内容嗅探判成 MP4，改什么后缀都白搭。
    need_pad = bool(icon_png) or main_kind == "mp4" and any(
        kind != "zip" for _, kind in rest)
    if need_pad:
        total += len(_ico_head(0, 0))
    try:
        with open(main_p, "rb") as src_fp, open(out_p, "wb") as dst_fp:
            base = len(_ico_head(0, 0)) if need_pad else 0
            if main_kind == "mp4":
                # 主身份是 mp4 时它必须打头，后面的数据接在最后一个 box 之后。
                # 播放器按 box 走，多余的尾巴会被忽略。
                # 垫了头就先写它，_mp4_copy 会把 box 内的偏移整体挪过去。
                if need_pad:
                    dst_fp.write(_ico_head(len(icon_png) if icon_png else 0, 0))
                    done += base
                    _emit(progress, done, total)
                done = _mp4_copy(src_fp, dst_fp, base, progress, done, total)
            else:
                while True:
                    chunk = src_fp.read(CHUNK)
                    if not chunk:
                        break
                    dst_fp.write(chunk)
                    done += len(chunk)
                    _emit(progress, done, total)

            for path, kind in rest:
                if kind in STRICT_FACE_KINDS:
                    warnings.append(
                        f"{path.name}（{FACE_LABEL.get(kind, kind)}）必须从第 0 字节开始读，"
                        f"排在后面打不开；想让它能开就挪到「文件1」")
                with open(path, "rb") as fp:
                    while True:
                        chunk = fp.read(CHUNK)
                        if not chunk:
                            break
                        dst_fp.write(chunk)
                        done += len(chunk)
                        _emit(progress, done, total)

            if icon_png:
                # 图标本体放在压缩包之前：ICO 目录项指向它就行，不必占文件尾
                icon_off = dst_fp.tell()
                dst_fp.write(icon_png)
                done += len(icon_png)
                _emit(progress, done, total)
                dst_fp.seek(0)
                dst_fp.write(_ico_head(len(icon_png), icon_off))
                dst_fp.seek(0, os.SEEK_END)

            if tail_zip is not None:
                temp_zip = _make_temp_file(out_p.parent, ".zip", tail_zip.stat().st_size)
                shutil.copyfile(tail_zip, temp_zip)
                if not _relocate_zip(temp_zip, done):
                    warnings.append("这个压缩包结构特殊，Windows 自带解压可能读不出，请用 7-Zip / WinRAR。")
                with open(temp_zip, "rb") as fp:
                    while True:
                        chunk = fp.read(CHUNK)
                        if not chunk:
                            break
                        dst_fp.write(chunk)
                        done += len(chunk)
                        _emit(progress, done, total)
    except BaseException:
        try:
            out_p.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        if temp_zip is not None:
            try:
                temp_zip.unlink(missing_ok=True)
            except OSError:
                pass

    faces_info = [(main_p.name, main_p.suffix.lower(), main_kind)]
    if icon_face is not None:
        # 双身份那张图被塞进图标里了，但它确实是一个能用的身份，得列出来
        faces_info.append((icon_face[0].name, icon_face[0].suffix.lower(),
                           icon_face[1]))
    for path, kind in rest:
        faces_info.append((path.name, path.suffix.lower(), kind))
    if tail_zip is not None:
        faces_info.append((tail_zip.name, ".zip", "zip"))

    return {"out": out_p, "out_size": out_p.stat().st_size,
            "faces": faces_info, "main_kind": main_kind,
            "warnings": warnings}






# --------------------------------------------------------------------------- #
# 哈希修改器
# --------------------------------------------------------------------------- #
def modify_hash(path: os.PathLike | str, n_bytes: int = 1,
                progress: Progress = None) -> dict:
    """在文件末尾追加 n 个随机字节，改变 MD5/SHA256（文件内容本身不受影响）。"""
    _trace("modify_hash 开始")
    target = Path(path).expanduser()
    _trace("modify_hash expanduser 完成")
    target = target.resolve()
    _trace(f"modify_hash resolve 完成 -> {target}")
    if not target.is_file():
        raise StegoError(f"找不到文件：{target}")
    _trace("modify_hash is_file 完成")
    n_bytes = max(1, min(int(n_bytes), MAX_HASH_BYTES))
    before = file_digests(target)
    size_before = target.stat().st_size
    _emit(progress, 0, 1)
    with open(target, "ab") as fp:
        fp.write(secrets.token_bytes(n_bytes))
    after = file_digests(target)
    _emit(progress, 1, 1)
    return {
        "path": target,
        "appended": n_bytes,
        "size_before": size_before,
        "size_after": target.stat().st_size,
        "before": before,
        "after": after,
    }


# --------------------------------------------------------------------------- #
# 命令行
# --------------------------------------------------------------------------- #
def _cli_hint(cover: Path, out: Path, enc_mode: str = "") -> str:
    # 打包成 exe 时 sys.argv[0] 就是 exe 本身，不再加 "python " 前缀
    exe = Path(sys.argv[0]).name
    call = exe if exe.lower().endswith(".exe") else f"python {exe}"
    size = human_size(out.stat().st_size)
    if enc_mode in (ENC_MODE_STD, ENC_MODE_AES):
        how = "标准 ZIP 密码" if enc_mode == ENC_MODE_STD else "AES-256"
        return (
            f"完成：{out}（{size}）\n"
            f"加密提示：内容用口令加密了（{how}），不过它就是一个标准的加密 ZIP——\n"
            f"  改后缀为 .zip，用 WinRAR 等解压软件打开、输入密码即可。\n"
            f"  用本工具也能一键提取：{call} reveal -i \"{out}\" -p"
        )
    if enc_mode == ENC_MODE_7Z:
        return (
            f"完成：{out}（{size}）\n"
            f"解压提示：这是「7z · 加密文件名」—— 连内部文件内容都加密了。\n"
            f"  ① 把后缀改成 .zip，任何解压软件都能打开，会看到里面只有一个 data.7z；\n"
            f"  ② 再用 7-Zip / WinRAR / 手机 ZArchiver 打开 data.7z，输密码才看得到真正的文件。\n"
            f"  两步都不需要本工具；本工具也能一步提取：{call} reveal -i \"{out}\" -p"
        )
    if enc_mode == ENC_MODE_LEGACY:
        return (
            f"完成：{out}（{size}）\n"
            f"加密提示：已用旧式加密块加密，只有本工具的「解除隐写」功能可解。\n"
            f"命令行用法：{call} reveal -i \"{out}\" -p"
        )
    return (
        f"完成：{out}（{size}）\n"
        f"解压提示：改后缀为 .zip 后用 WinRAR 等解压软件打开即可；"
        f"本工具也能一键提取：{call} reveal -i \"{out}\""
    )


def run_cli(argv: list) -> int:
    _trace(f"run_cli 进入，argv={argv!r}")
    parser = argparse.ArgumentParser(
        prog="stego_tool.py",
        description=f"{APP_NAME} v{APP_VERSION} —— 文件隐写与多面体小工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python stego_tool.py hide -i D:\\a.txt -c cover.mp4\n"
            "  python stego_tool.py hide -i D:\\资料 -c cover.jpg -o out.jpg\n"
            "  python stego_tool.py hide -i D:\\资料 -c cover.mp4 -p      # 口令加密\n"
            "  python stego_tool.py hide -i D:\\资料 -c cover.mp4 -p -E aes # AES-256 加密\n"
            "  python stego_tool.py reveal -i out.jpg -o D:\\提取到\n"
            "  python stego_tool.py reveal -i out.mp4 -p                  # 解加密文件\n"
            "  python stego_tool.py hash -i out.mp4 -n 8\n"
            "  python stego_tool.py info -i out.mp4\n"
            "  python stego_tool.py faces 视频.mp4 图.png 说明.pdf 内容.zip\n"
            "  python stego_tool.py            # 不带参数 = 打开图形界面\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_hide = sub.add_parser("hide", help="隐写：把文件/文件夹塞进外壳")
    p_hide.add_argument("-i", "--input", required=True, help="要隐藏的文件或文件夹")
    p_hide.add_argument("-c", "--cover", help="外壳文件（任意文件；视频/图片最不显眼）")
    p_hide.add_argument("-o", "--output", help="输出文件（默认 <原名>_hidden.<外壳后缀>）")
    p_hide.add_argument("-p", "--password", nargs="?", const="-",
                        help="口令加密；只写 -p 会提示输入（不留命令行历史）")
    p_hide.add_argument("-E", "--enc-mode", default=ENC_MODE_STD,
                        choices=[ENC_MODE_STD, ENC_MODE_AES, ENC_MODE_7Z, ENC_MODE_LEGACY],
                        help="加密方式：std=标准 ZIP 密码（默认，最通用），"
                             "aes=AES-256 加密 ZIP，7z=连文件名一起加密，"
                             "legacy=旧式加密块（仅本工具）")

    p_rev = sub.add_parser("reveal", help="解除隐写：从隐写文件里提取内容")
    p_rev.add_argument("-i", "--input", required=True, help="隐写文件")
    p_rev.add_argument("-o", "--output", help="提取到哪个目录（默认与原文件同目录）")
    p_rev.add_argument("--no-rename", action="store_true", help="同名文件直接覆盖")
    p_rev.add_argument("-p", "--password", nargs="?", const="-",
                       help="加密文件的密码；只写 -p 会提示输入")

    p_hash = sub.add_parser("hash", help="哈希修改器：末尾追加随机字节改变哈希")
    p_hash.add_argument("-i", "--input", required=True, help="要修改的文件")
    p_hash.add_argument("-n", "--bytes", type=int, default=1,
                        help=f"追加的随机字节数（1-{MAX_HASH_BYTES}，默认 1）")

    p_info = sub.add_parser("info", help="检查文件里是否藏着压缩包")
    p_info.add_argument("-i", "--input", required=True, help="要检查的文件")
    p_info.add_argument("-p", "--password", nargs="?", const="-",
                        help="加密文件的密码（可选，给了才列出内容）")

    p_faces = sub.add_parser(
        "faces", help="多面体（面列表）：给几个现成文件，缝成一个多身份文件")
    p_faces.add_argument("files", nargs="+",
                         help="第一个是双击打开的主身份，后面每多一个就多一个面")
    p_faces.add_argument("-o", "--output", help="输出文件（默认 <主身份名>_polyhedron.<后缀>）")

    args = parser.parse_args(argv)

    def bar(done: int, total: int) -> None:
        pct = int(done * 100 / total) if total else 0
        sys.stdout.write(f"\r  [{pct:3d}%] {human_size(done)} / {human_size(total)}")
        sys.stdout.flush()

    def ask_password(value: str | None) -> str | None:
        if not value:
            return None
        if value == "-":
            return getpass.getpass("请输入密码：") or None
        return value

    try:
        if args.cmd == "hide":
            cover = args.cover
            if not cover:
                for cand in sorted(Path.cwd().glob("*")):
                    if cand.is_file() and media_kind(cand):
                        cover = str(cand)
                        break
                if not cover:
                    raise StegoError("没有指定外壳文件（-c），当前目录里也没有视频/图片")
            info = hide(args.input, cover, args.output, bar,
                        password=ask_password(args.password),
                        enc_mode=args.enc_mode)
            sys.stdout.write("\n")
            print(_cli_hint(info["cover"], info["out"], info["enc_mode"]))
            print(f"  外壳：{info['cover'].name}（{info['cover_kind']}，{human_size(info['cover_size'])}）")
            print(f"  内容：{info['files']} 个文件，原始 {human_size(info['raw_size'])}")
            print(f"  预计：隐写后 {human_size(info['out_size'])}，体积比 {info['ratio']:.2f}x")
            if info["warning"]:
                print(f"  ⚠ {info['warning']}")
            return 0

        if args.cmd == "reveal":
            info = reveal(args.input, args.output, rename=not args.no_rename,
                          progress=bar, password=ask_password(args.password))
            sys.stdout.write("\n")
            print(f"完成：解出 {len(info['files'])} 个文件到 {info['out_dir']}")
            for path in info["files"][:20]:
                print(f"  - {path.name}")
            if len(info["files"]) > 20:
                print(f"  ...（另有 {len(info['files']) - 20} 个文件）")
            if info["trailing"]:
                print(f"  提示：隐藏数据之后还有 {info['trailing']} 字节（可能是哈希修改字节），已忽略")
            if info.get("warning"):
                print(f"  ⚠ {info['warning']}")
            return 0

        if args.cmd == "hash":
            info = modify_hash(args.input, args.bytes)
            sys.stdout.write("\n")
            print(f"已追加 {info['appended']} 个随机字节：{info['path'].name}")
            print(f"  体积：{human_size(info['size_before'])} → {human_size(info['size_after'])}")
            print(f"  MD5    {info['before']['md5']}  →  {info['after']['md5']}")
            print(f"  SHA256 {info['before']['sha256']}")
            print(f"         {info['after']['sha256']}")
            return 0

        if args.cmd == "faces":
            info = build_faces(args.files, out=args.output)
            print(f"完成：{info['out']}")
            for name, suffix, kind in info["faces"]:
                print(f"  {name} -> {suffix}  {FACE_LABEL.get(kind, kind)}")
            for w in info["warnings"]:
                print(f"  注意：{w}")
            return 0


        if args.cmd == "info":
            info = inspect(args.input, password=ask_password(args.password))
            print(f"文件：{Path(args.input).name}（{info['kind'] or '普通文件'}，{human_size(info['size'])}）")
            mode = info.get("enc_mode", "")
            if mode in (ENC_MODE_STD, ENC_MODE_AES):
                how = "标准 ZIP 密码" if mode == ENC_MODE_STD else "WinZip AES-256"
                print(f"类型：加密 ZIP（{how}）——改后缀成 .zip 后用解压软件输密码即可")
                print(f"压缩包在偏移 {info['zip_start']}，长 {human_size(info['zip_size'])}")
            elif mode == ENC_MODE_7Z:
                print("类型：7z 加密块（文件名加密）——看不到内容清单，需要密码")
                print(f"7z 数据在偏移 {info['zip_start']}，长 {human_size(info['plain_size'])}")
            elif mode == ENC_MODE_LEGACY:
                print("类型：旧式加密块（SBXCRYPT）——看不到内容，需要正确密码才能解密")
                print(f"密文在偏移 {info['zip_start']}，密文长 {human_size(info['plain_size'])}")
            else:
                print("类型：明文 ZIP（改后缀为 .zip 即可用 WinRAR 解压）")
                print(f"压缩包在偏移 {info['zip_start']}，长 {human_size(info['zip_size'])}")
            print(f"隐藏数据之后剩余 {info['trailing']} 字节（>0 常见于哈希修改器追加的随机字节）")
            if info["encrypted"] and not info["entries"]:
                print("（输入密码可列出内容：info -i 文件 -p）")
            else:
                print(f"包含 {len(info['entries'])} 个条目：")
                for name in info["entries"][:30]:
                    print(f"  - {name}")
            return 0
    except StegoError as exc:
        sys.stdout.write("\n")
        print(f"错误：{exc}")
        return 1
    except KeyboardInterrupt:
        print("\n已取消")
        return 130
    return 0


# --------------------------------------------------------------------------- #
# 图形界面
# --------------------------------------------------------------------------- #
# 拖拽支持：Tk 本身收不到文件拖放。这里优先用 tkinterdnd2（tkdnd 的 Tcl 扩展），
# 它的事件走 Tcl 事件队列，稳定；没装就优雅降级成「只有按钮」，其它功能不受影响。
# （试过用 ctypes 子类化窗口过程去接 WM_DROPFILES，在 Python 3.12 + Tk 下会
#   触发 “PyEval_RestoreThread: GIL is released” 直接把进程带走，所以放弃。）
def _dnd_base_class() -> tuple:
    """返回 (窗口基类, 拖放类型, 不可用原因)。"""
    import tkinter as tk

    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
    except Exception:
        return tk.Tk, None, "未安装 tkinterdnd2，拖拽功能已关闭"

    try:                       # 真的把 tkdnd 库加载一次，确认这个环境能用
        probe = TkinterDnD.Tk()
        probe.withdraw()
        probe.update_idletasks()
        probe.destroy()
    except Exception as exc:   # noqa: BLE001 - 加载失败就降级
        return tk.Tk, None, f"tkdnd 库加载失败（{exc}），拖拽功能已关闭"

    return TkinterDnD.Tk, DND_FILES, ""


def run_gui() -> int:
    import queue
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox, ttk

    try:  # 让高分屏不糊
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    BaseTk, DND_FILES, dnd_reason = _dnd_base_class()

    class App(BaseTk):
        def __init__(self) -> None:
            super().__init__()
            self.ui_cfg = load_ui_config()
            self._logs: list = []
            self._dots: list = []
            self.title(APP_TITLE)
            self._apply_icon()
            self._apply_size()
            self.busy = False
            self._queue: "queue.Queue" = queue.Queue()
            self._last_tick = time.time()
            self._slow_hint_shown = False

            self._init_style()

            cfg = self.ui_cfg
            self.header = TemplateHeader(self, self.pal, mode="隐写")
            self.header.pack(fill="x")

            self.notebook = RoundTabs(self, self.pal)
            self.notebook.on_change = self._on_tab_change
            self.notebook.pack(fill="both", expand=True, padx=12, pady=(10, 6))

            self._dnd_type = DND_FILES       # 先定好，页签里的输入框才好注册成放置目标
            self._build_hide_tab()
            self._build_reveal_tab()
            self._build_hash_tab()
            self._build_poly_tab()
            self._build_ui_tab()          # ⑤ 界面（挪到说明前面）
            self._build_about_tab()       # ⑥ 说明

            self.notebook.bar.pack_forget()      # 页签栏不要了，改用右上角那排图标
            self.modebar = ModeBar(self, self.pal, list(cfg["tab_titles"]),
                                   self._pick_mode)
            bar_y = max(0, (self.header.winfo_reqheight() - self.modebar.SIZE) // 2)
            self.modebar.place(relx=1.0, x=-12, y=bar_y, anchor="ne")
            tk.Misc.tkraise(self.modebar)

            hint = "就绪 · 可以直接把文件拖进窗口" if DND_FILES else (dnd_reason or "就绪")
            self.status = ttk.Label(self, text=hint, style="Status.TLabel", anchor="w")
            self._idle_after = None
            # 排在 notebook 之前 pack：否则 notebook 要够高度，会把状态栏挤到窗外
            self.status.pack(side="bottom", fill="x", padx=14, pady=(0, 8),
                             before=self.notebook)

            # 拖拽：整个窗口也是放置目标（落到空白处就按页签自动分派）
            if DND_FILES:
                try:
                    self.drop_target_register(DND_FILES)
                    self.dnd_bind("<<Drop>>", self._on_drop_event)
                except Exception:
                    self._dnd_type = None

            self.after(120, self._drain_queue)
            self._pulse_phase = 0.0
            self._pulse_slice = 0
            self._pulse_running = False
            self._sync_pulse()

        def _pulse_on(self) -> bool:
            """现在该不该让点阵动？环境变量能一刀切关掉（跑测试时用）。"""
            if os.environ.get("FITOOLS_NO_PULSE") or _DOT_PULSE_MS <= 0:
                return False
            return bool(self.ui_cfg.get("pulse", False))

        def _sync_pulse(self) -> None:
            """按当前开关决定是继续排帧还是停下。"""
            if self._pulse_on():
                if not self._pulse_running:
                    self._pulse_running = True
                    self.after(_DOT_PULSE_MS, self._pulse_tick)
            else:
                self._pulse_running = False

        def _pulse_rest(self) -> None:
            """停下时把点恢复成基准大小，免得僵在放大/缩小那一帧。"""
            for dots in getattr(self, "_dots", []):
                for index in range(_DOT_PULSE_SLICES):
                    try:
                        dots.pulse(0.0, index)
                    except tk.TclError:
                        pass

        def _pulse_tick(self) -> None:
            """让点阵背景「呼吸」：只改半径，不重画点，所以几乎不占 CPU。"""
            if not self._pulse_on():
                self._pulse_running = False
                self._pulse_rest()
                return
            self._pulse_phase += _DOT_PULSE_STEP
            self._pulse_slice = (getattr(self, "_pulse_slice", 0) + 1) % _DOT_PULSE_SLICES
            for dots in getattr(self, "_dots", []):
                if not dots.winfo_ismapped():      # 看不见的页签不必算
                    continue
                try:
                    dots.pulse(self._pulse_phase, self._pulse_slice)
                except tk.TclError:
                    pass
            if self._pulse_on():
                self.after(_DOT_PULSE_MS, self._pulse_tick)
            else:
                self._pulse_running = False

        # ---------------- 界面配置 ----------------
        def _font(self, delta: int = 0, bold: bool = False) -> tuple:
            size = max(6, int(self.ui_cfg["font_size"]) + delta)
            family = self.ui_cfg["font_family"]
            return (family, size, "bold") if bold else (family, size)

        def _apply_size(self) -> None:
            # 尺寸没变就别碰 geometry()：它会让整窗重新布局，
            # 换主题那一下跟着触发全局 Configure，控件会一帧画在旧尺寸上（看着像缺一块）
            want = (int(self.ui_cfg["window_w"]), int(self.ui_cfg["window_h"]))
            if (self.winfo_width(), self.winfo_height()) != want:
                self.geometry(f"{want[0]}x{want[1]}")

        def _init_style(self) -> None:
            """按当前配置重建整套 ttk 样式（深色主题要连输入框一起调）。"""
            cfg = self.ui_cfg
            fresh = _palette_from(cfg)          # 自绘控件从这里取色/取圆角
            if getattr(self, "pal", None) is None:
                self.pal = fresh
            else:
                # 原地更新：控件都持有同一个 dict 的引用，换主题时不用重新挂
                self.pal.clear()
                self.pal.update(fresh)
            pal = self.pal
            bg, accent, muted = cfg["bg"], cfg["accent"], cfg["muted"]
            dark = _is_dark(bg)
            fg = "#e8edf3" if dark else "#1b1f24"
            field = "#333b47" if dark else "#ffffff"
            tab_bg = "#3a424e" if dark else "#e6ecf4"
            accent_active = _shift_light(accent, -18 if not dark else 18)
            accent_disabled = _mix(accent, bg, 0.55)

            style = ttk.Style(self)
            if style.theme_use() != "clam":      # 只切一次：反复 theme_use 会让已建控件不重绘
                try:
                    style.theme_use("clam")
                except tk.TclError:
                    pass
            self.configure(bg=bg)
            style.configure(".", font=self._font(), background=bg, foreground=fg)
            style.configure("TFrame", background=bg)
            style.configure("TLabel", background=bg, foreground=fg)
            style.configure("TLabelframe", background=bg, borderwidth=1)
            style.configure("TLabelframe.Label", background=bg, foreground=accent,
                            font=self._font(bold=True))
            style.configure("TButton", padding=(12, 6), background=tab_bg, foreground=fg)
            style.map("TButton", background=[("active", _shift_light(tab_bg, -10))])
            style.configure("Accent.TButton", background=accent, foreground="white",
                            font=self._font(bold=True), padding=(18, 8))
            style.map("Accent.TButton",
                      background=[("disabled", accent_disabled), ("active", accent_active)])
            style.configure("TCheckbutton", background=bg, foreground=fg)
            edge = _mix(muted, bg, 0.45)
            # 注意：clam 下给 Entry/Combobox 设 padding 会把输入框压成一个小方块（实测过），
            # 想加内边距只能改 layout，这里就别碰了。
            style.configure("TEntry", fieldbackground=field, foreground=fg,
                            insertcolor=fg, bordercolor=edge)
            style.map("TEntry",
                      fieldbackground=[("readonly", field)],
                      bordercolor=[("focus", accent)])
            style.configure("TSpinbox", fieldbackground=field, foreground=fg,
                            background=tab_bg, arrowcolor=fg, bordercolor=edge,
                            insertcolor=fg)
            style.map("TSpinbox",
                      fieldbackground=[("readonly", field)],
                      arrowcolor=[("disabled", muted)])
            style.configure("TCombobox", fieldbackground=field, foreground=fg,
                            background=tab_bg, arrowcolor=fg, bordercolor=edge,
                            selectbackground=accent, selectforeground="white")
            # clam 的 Combobox 在 readonly 状态下走的是另一套颜色，不 map 就会变成一条竖线
            style.map("TCombobox",
                      fieldbackground=[("readonly", field), ("!disabled", field)],
                      foreground=[("readonly", fg), ("!disabled", fg)],
                      background=[("readonly", tab_bg), ("active", tab_bg)],
                      arrowcolor=[("!disabled", fg), ("disabled", muted)],
                      selectbackground=[("readonly", field)],
                      selectforeground=[("readonly", fg)])
            style.configure("TNotebook", background=bg, borderwidth=0)
            style.configure("TNotebook.Tab", padding=(18, 8), background=tab_bg,
                            foreground=fg)
            style.map("TNotebook.Tab",
                      background=[("selected", accent)],
                      foreground=[("selected", "white")])
            style.configure("TProgressbar", background=accent)
            style.configure("Status.TLabel", foreground=muted, font=self._font(-1))

            # 自绘控件共用的颜色/尺寸表（页签构建时要用，所以在这里就建好）
            self.pal = _palette_from(cfg)
            pal = self.pal
            # 嵌在自绘 Canvas 里的 ttk 控件：把边框和外层留白全去掉，只留内容
            style.configure("Round.TCombobox", fieldbackground=pal["field"],
                            foreground=pal["field_fg"], background=pal["field"],
                            arrowcolor=pal["field_fg"], bordercolor=pal["field"],
                            lightcolor=pal["field"], darkcolor=pal["field"],
                            borderwidth=0, relief="flat")
            style.map("Round.TCombobox",
                      fieldbackground=[("readonly", pal["field"]),
                                       ("!disabled", pal["field"])],
                      foreground=[("readonly", pal["field_fg"]),
                                  ("!disabled", pal["field_fg"])],
                      background=[("readonly", pal["field"]),
                                  ("active", pal["field"])],
                      # 选完值后 Combobox 会把文字整段选中，不压住 select 色就会闪出白底
                      selectbackground=[("readonly", pal["field"]),
                                        ("!disabled", pal["field"])],
                      selectforeground=[("readonly", pal["field_fg"]),
                                        ("!disabled", pal["field_fg"])],
                      arrowcolor=[("!disabled", pal["field_fg"]),
                                  ("disabled", muted)])
            style.configure("Round.TSpinbox", fieldbackground=pal["field"],
                            foreground=pal["field_fg"], background=pal["field"],
                            arrowcolor=pal["field_fg"], bordercolor=pal["field"],
                            lightcolor=pal["field"], darkcolor=pal["field"],
                            borderwidth=0, relief="flat")
            style.map("Round.TSpinbox",
                      fieldbackground=[("readonly", pal["field"]),
                                       ("!disabled", pal["field"])],
                      foreground=[("!disabled", pal["field_fg"])],
                      arrowcolor=[("!disabled", pal["field_fg"])])

        def _apply_theme(self) -> None:
            """把配置立刻套到已经建好的窗口上（改一下就能看到效果）。"""
            cfg = self.ui_cfg
            # 注意 _init_style 是“原地更新” self.pal 的，必须先把旧值拷出来
            old_pal = dict(self.pal) if getattr(self, "pal", None) else None
            self._init_style()
            header = getattr(self, "header", None)
            if header is not None:
                header.refresh(self.pal)
            bar = getattr(self, "modebar", None)
            if bar is not None:
                try:
                    bar.refresh(self.pal)
                    tk.Misc.tkraise(bar)
                except tk.TclError:
                    pass
            self.status.configure(style="Status.TLabel")
            dark = _is_dark(cfg["bg"])
            for box in self._logs:
                try:
                    box.configure(bg="#2b3340" if dark else "#ffffff",
                                  fg="#e8edf3" if dark else "#1b1f24",
                                  insertbackground="#e8edf3" if dark else "#1b1f24")
                except tk.TclError:
                    pass
            for index, title in enumerate(cfg["tab_titles"]):
                try:
                    self.notebook.tab(index, text=title)
                except tk.TclError:
                    break
            about = getattr(self, "_about_text", None)
            if about is not None:
                try:
                    about.configure(font=self._font(),
                                    bg="#2b3340" if dark else cfg["card"],
                                    fg="#e8edf3" if dark else cfg["fg"])
                except tk.TclError:
                    pass
            hint = getattr(self, "ui_hint", None)
            if hint is not None:
                try:
                    hint.configure(foreground=cfg["muted"])
                except tk.TclError:
                    pass
            self._apply_size()
            # 普通 tk 控件（Frame/Label）不会自己换色，按旧→新映射逐个改
            if old_pal:
                self._retint(old_pal, self.pal)
            # 自绘控件（圆角按钮/输入框/页签…）要自己重画一遍。
            # 同步画，别 update_idletasks()：那会强制 Tk 立刻刷一帧，
            # 把还没画完的样子推到屏幕上（按钮缺半截就是这么来的）。
            # 也别 after_idle 往后拖——拖了等于让「旧色的半截」多停留一会儿。
            self._refresh_painted(self)
            # 点阵背景不是“控件”，refresh 要带上新配色才会换底；
            # 但重渲一帧是纯 Python 逐像素，改个行距不该把十几块点阵全算一遍，
            # 所以只在这两个真影响点颜色的值变了时才重渲
            # 一块点阵重渲要 0.4 秒（12 帧 × 逐像素），12 块就是 5 秒多。
            # 所以只立刻画当前看得见的那几块，其余打个待办，切到那个页签再画。
            dot_keys = ("bg", "fg")
            if old_pal is None or any(old_pal.get(k) != self.pal.get(k)
                                      for k in dot_keys):
                for dots in getattr(self, "_dots", []):
                    try:
                        if dots.winfo_ismapped():
                            dots.refresh(self.pal)
                            dots._pending_pal = None
                        else:
                            dots._pending_pal = self.pal
                    except tk.TclError:
                        pass
            # ttk 控件不会因为 style.configure 自动重画，得踢它一下。
            # 别接 update_idletasks()：那会把「重排还没走完」的中间帧推上屏，
            # 用户看到的就是按钮只画了半截，一闪再恢复。
            try:
                self.event_generate("<<ThemeChanged>>")
            except tk.TclError:
                pass

        def _retint(self, old: dict, new: dict) -> None:
            """把普通 tk 控件的 bg/fg 从旧配色挪到新配色（自绘控件另走 refresh）。

            之所以不能像 ttk 那样靠 style 自动生效：这些控件是在建窗口时就把
            颜色写死进去的，换肤时只能按“旧色 → 新色”的对应关系挨个改。
            """
            bg_map = {str(old[k]).lower(): new[k]
                      for k in ("bg", "card", "field", "btn_bg", "accent")
                      if k in old and k in new}
            fg_map = {str(old[k]).lower(): new[k]
                      for k in ("fg", "muted", "field_fg")
                      if k in old and k in new}

            def walk(widget) -> None:
                for child in widget.winfo_children():
                    cls = child.winfo_class()
                    try:
                        if cls in ("Frame", "Toplevel", "Label", "Canvas"):
                            bg = str(child.cget("bg")).lower()
                            if bg in bg_map:
                                child.configure(bg=bg_map[bg])
                        if cls == "Label":
                            fg = str(child.cget("fg")).lower()
                            if fg in fg_map:
                                child.configure(fg=fg_map[fg])
                    except tk.TclError:
                        pass
                    walk(child)

            walk(self)

        def _refresh_painted(self, widget) -> None:
            """主题一换，把整棵控件树里所有自绘控件重新画一遍。

            只画当前实际显示着的那些：六个页签里五个是隐藏的，把它们也重画
            一遍纯属浪费——实测整棵树全画要 5.4 秒，跳过隐藏的能砍掉九成。
            """
            for child in widget.winfo_children():
                if isinstance(child, DotBackground):
                    # 点阵的重渲是纯 Python 逐像素、一块就要 0.4 秒，
                    # 交给 _apply_theme 按「配色真变了没」统一决定，别在这里顺手又算一遍
                    continue
                refresh = getattr(child, "refresh", None)
                if callable(refresh):
                    try:
                        # 先撤掉排队的节流重画：否则 70ms 后它又 delete 一遍，
                        # 换肤那一下就能看见按钮缺一块又补回来
                        cancel = getattr(child, "_cancel_redraw", None)
                        if callable(cancel):
                            cancel()
                        refresh(self.pal)
                    except TypeError:
                        try:
                            refresh()
                        except Exception:  # noqa: BLE001
                            pass
                    except Exception:  # noqa: BLE001 - 单个控件刷新失败不该拖垮换肤
                        pass
                if refresh is None or child.winfo_ismapped():
                    self._refresh_painted(child)
            tabs = getattr(self, "notebook", None)
            if widget is self and tabs is not None:
                try:
                    tabs.refresh(self.pal)
                except Exception:  # noqa: BLE001
                    pass

        # ---------------- 通用小部件 ----------------
        def _apply_icon(self) -> None:
            """把窗口/任务栏图标换成小鲸鱼（找不到图标文件就保持 Tk 默认）。

            两套一起上：
              1. `iconphoto` + 七张 PNG —— Tk 按 DPI 和场景自己挑一张，
                 任务栏 32px、Alt-Tab 48px、开始菜单 256px 都能拿到原尺寸，
                 缩放痕迹最小；
              2. `iconbitmap` 兜底 —— 万一 PNG 没打进去，还有 .ico 可用。

            注意：`iconbitmap(default=...)` 只影响**之后新建**的 Toplevel，
            主窗口本身得用不带 default 的写法才会换 —— 只写 default 的话，
            任务栏上依然是 Tk 那根羽毛（这个坑实测过 WM_GETICON 才确认）。
            """
            # 这里只走 iconbitmap —— 给一个多尺寸 .ico，Windows 会按场景
            # 自己挑 16/24/32/48/256，是原生分辨率，清楚。
            #
            # 试过 iconphoto + 七张 PNG：Tk 把第一张（16px）当成默认图标交给
            # 系统，任务栏 32px 时那张被放大，糊成一团白雾。删掉。

            icon = resource_path(ICON_NAME)
            if icon is None:
                return
            try:
                self.iconbitmap(str(icon))
            except Exception:  # noqa: BLE001
                return
            try:                       # 顺手把以后弹出的子窗口也统一
                self.iconbitmap(default=str(icon))
            except Exception:  # noqa: BLE001
                pass
            # iconbitmap 走的是 Tk 的 LoadImage(SM_CXICON)，只拿到 32px 那张；
            # 任务栏在 125%/175% 缩放下需要 30/42px，只能把 32 放大，于是永远
            # 糊。这里绕过 Tk，直接按文件加载大图再 WM_SETICON，让系统从 256
            # 往下缩，质量好得多。
            try:
                self.after(60, self._set_win_icon)
            except Exception:  # noqa: BLE001
                pass

        def _set_win_icon(self) -> None:
            """用 Win32 直接给窗口换大/小图标（Tk 那条路只会拿 32px）。"""
            icon = resource_path(ICON_NAME)
            if icon is None:
                return
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                hwnd = wintypes.HWND(int(self.wm_frame(), 16))
                if not hwnd:
                    return
                IMAGE_ICON = 1
                LR_LOADFROMFILE = 0x0010
                WM_SETICON = 0x0080
                ICON_SMALL, ICON_BIG = 0, 1
                user32.LoadImageW.restype = wintypes.HANDLE
                for kind, side in ((ICON_BIG, 256), (ICON_SMALL, 32)):
                    h = user32.LoadImageW(None, str(icon), IMAGE_ICON,
                                          side, side, LR_LOADFROMFILE)
                    if h:
                        user32.SendMessageW(hwnd, WM_SETICON, kind, h)
            except Exception:  # noqa: BLE001
                pass

        def _label(self, parent, text: str, fg: str = None, bold: bool = False,
                   size_delta: int = 0, **kw) -> "RoundLabel":
            """统一的文字标签：自绘在点阵背景上（实心 bg 会挡住后面的点）。"""
            return RoundLabel(parent, text, palette=self.pal,
                              fg=fg, bold=bold,
                              size_delta=size_delta, **kw)

        def _path_row(self, parent, row: int, label: str, var: tk.StringVar,
                      command, button: str = "浏览…", on_drop=None):
            """on_drop：传了就说明这一栏自己也是个放置目标，拖到框里直接填这一栏。"""
            gap = self.pal["gap"]
            self._label(parent, label).grid(row=row, column=0, sticky="w", pady=gap)
            entry = RoundEntry(parent, textvariable=var, palette=self.pal)
            entry.grid(row=row, column=1, sticky="ew", padx=8, pady=gap)
            btn = RoundButton(parent, text=button, command=command,
                              palette=self.pal, min_width=88)
            btn.grid(row=row, column=2, pady=gap)
            if on_drop is not None:
                self._make_drop_target(entry, on_drop)
                self._make_drop_target(entry.inner, on_drop)
            return entry

        def _make_drop_target(self, widget, handler) -> None:
            if not self._dnd_type:
                return
            try:
                widget.drop_target_register(self._dnd_type)
                widget.dnd_bind("<<Drop>>", lambda event: self._on_drop_here(event, handler))
            except Exception:  # noqa: BLE001 - 单个框注册失败不该让整个界面起不来
                pass

        def _on_drop_here(self, event, handler) -> None:
            """拖到某个输入框上：只填这一栏，不做猜测。"""
            data = getattr(event, "data", "") or ""
            try:
                paths = list(self.tk.splitlist(data))
            except Exception:
                paths = [data]
            for path in paths:
                if path and os.path.exists(path):
                    if self.busy:
                        self.status.configure(text="正在处理中，等这一轮跑完再拖吧～")
                        return
                    handler(path)
                    return

        def _log_box(self, parent, row: int, height: int = 9) -> tk.Text:
            dark = _is_dark(self.ui_cfg["bg"])
            panel = RoundPanel(parent, palette=self.pal, padding=8, height=height * 22)
            panel.grid(row=row, column=0, columnspan=3, sticky="nsew", pady=(10, 32))
            box = tk.Text(panel.inner, height=height, wrap="word", relief="flat", bd=0,
                          bg="#2b3340" if dark else "white",
                          fg="#e8edf3" if dark else "#22303f",
                          insertbackground="#e8edf3" if dark else "#22303f",
                          font=("Consolas", max(8, int(self.ui_cfg["font_size"]) - 1)),
                          padx=10, pady=8)
            box.pack(fill="both", expand=True)
            self._logs.append(box)      # 换主题时要一起改色
            return box

        def _password_row(self, parent, row: int, label: str,
                          var: tk.StringVar, show_var: tk.BooleanVar,
                          build_extra=None) -> None:
            gap = self.pal["gap"]
            self._label(parent, label).grid(row=row, column=0, sticky="w", pady=gap)
            # 右边留 0：这一行跨了两列，右边还得接「显示密码」和加密方式下拉
            # 左边必须和 _path_row 的 padx=8 对齐，否则密码框会比上面几个框偏左
            line = tk.Frame(parent, bg=self.pal["bg"])
            line.grid(row=row, column=1, columnspan=2, sticky="ew",
                      padx=(8, 0), pady=gap)
            entry = RoundEntry(line, textvariable=var, palette=self.pal, show="●")

            def toggle() -> None:
                entry.configure(show="" if show_var.get() else "●")

            check = RoundCheck(line, text="显示密码", variable=show_var,
                               command=toggle, palette=self.pal)
            check.pack(side="right", padx=(14, 4))
            if build_extra is not None:
                build_extra(line)          # 从右往左继续堆，密码框最后吃剩下的宽度
            entry.pack(side="left", fill="x", expand=True)

        def _mode_extra(self, line) -> None:
            """密码行右边接「加密方式 + 下拉」，照参考图排在同一行。"""
            self.cb_hide_mode = RoundCombo(
                line,
                values=[ENC_MODE_SHORT[m] for m in
                        (ENC_MODE_STD, ENC_MODE_AES, ENC_MODE_7Z, ENC_MODE_LEGACY)],
                textvariable=self.v_hide_mode, palette=self.pal, width=214)
            self.cb_hide_mode.pack(side="right")
            self._label(line, "加密方式").pack(side="right", padx=(16, 8))
            self.v_hide_mode.trace_add("write", lambda *_: self._refresh_mode_hint())

        def _log(self, text: str) -> None:
            index = self.notebook.index("current")
            box = self.log_hide if index == 0 else (
                self.log_reveal if index == 1 else (
                    self.log_hash if index == 2 else self.log_poly))
            box.configure(state="normal")
            box.insert("end", f"[{time.strftime('%H:%M:%S')}] {text}\n")
            box.see("end")
            box.configure(state="disabled")

        def _log_to(self, box: tk.Text, text: str) -> None:
            box.configure(state="normal")
            box.insert("end", f"[{time.strftime('%H:%M:%S')}] {text}\n")
            box.see("end")
            box.configure(state="disabled")

        def _action_buttons(self) -> tuple:
            """所有页签的主按钮（新加页签时不用回头改 _set_busy）。"""
            return tuple(b for b in (getattr(self, "btn_hide", None),
                                     getattr(self, "btn_reveal", None),
                                     getattr(self, "btn_hash", None),
                                     getattr(self, "btn_poly", None)) if b is not None)

        def _progress_bars(self) -> tuple:
            return tuple(b for b in (getattr(self, "pb_hide", None),
                                     getattr(self, "pb_reveal", None),
                                     getattr(self, "pb_hash", None),
                                     getattr(self, "pb_poly", None)) if b is not None)

        def _idle_status(self) -> str:
            """空闲时状态栏该说什么——拖拽可用和不可用两种。"""
            if DND_FILES:
                return "就绪 · 可以直接把文件拖进窗口"
            return dnd_reason or "就绪"

        def _set_busy(self, busy: bool, text: str = "") -> None:
            self.busy = busy
            state = "disabled" if busy else "normal"
            for btn in self._action_buttons():
                btn.configure(state=state)
            if not busy:
                self._slow_hint_shown = False
            if text:
                self.status.configure(text=text)
            if not busy:
                # 「完成」「出错」只是过一下，3 秒后退回空闲提示，
                # 免得下次想拖文件时看到一句已经过期的状态
                self._idle_after = self.after(
                    3000, lambda: self._restore_idle_status())

        def _restore_idle_status(self) -> None:
            self._idle_after = None
            if not self.busy:
                self.status.configure(text=self._idle_status())

        def _progress(self, done: int, total: int) -> None:
            pct = int(done * 100 / total) if total else 0
            self._last_tick = time.time()
            self._queue.put(("progress", pct))

        def _check_slow(self) -> None:
            """干活超过 15 秒一点动静都没有时，明确告诉用户在等磁盘，
            而不是让进度条杵在那儿像死机。"""
            if not self.busy or self._slow_hint_shown:
                return
            if time.time() - self._last_tick < 15:
                return
            self._slow_hint_shown = True
            self.status.configure(
                text="还在等磁盘写入…（如果一直不动，多半是安全软件拦了输出目录，"
                     "换个目录比如 D 盘试试）")
            self._log("已经 15 秒没有进度了：可能在等磁盘写入，或者安全软件"
                      "正在检查这个文件/文件夹。")

        def _pick_mode(self, index: int) -> None:
            """右上角那排图标被点了，切到对应那一页。"""
            self.notebook.select(index)

        def _on_tab_change(self, index: int) -> None:
            """切页签时把顶部「当前模式：xxx_」换成这一页的名字。"""
            try:
                title = str(self.ui_cfg["tab_titles"][int(index)])
            except (IndexError, KeyError, TypeError, ValueError):
                title = ""
            mode = title.split(" ", 1)[1].strip() if " " in title else title
            header = getattr(self, "header", None)
            if header is not None and mode:
                header.set_mode(mode)
            bar = getattr(self, "modebar", None)
            if bar is not None:
                bar.set_current(int(index))
            # 换主题时跳过的那些页签，切过来这一下把自家的点阵补画上
            self.after(20, self._flush_pending_dots)

        def _flush_pending_dots(self) -> None:
            for dots in getattr(self, "_dots", []):
                pal = getattr(dots, "_pending_pal", None)
                if pal is None:
                    continue
                try:
                    if dots.winfo_ismapped():
                        dots.refresh(pal)
                        dots._pending_pal = None
                except tk.TclError:
                    pass

        def _drain_queue(self) -> None:
            # 这里是最关键的「界面心跳」：无论处理消息时出了什么问题，
            # 都必须把下一次 after 排上，否则界面就再也不刷新，看起来像死机。
            try:
                while True:
                    kind, payload = self._queue.get_nowait()
                    if kind == "progress":
                        for bar in self._progress_bars():
                            bar.configure(value=payload)
                    elif kind == "status":
                        self.status.configure(text=payload)
                    elif kind == "log":
                        box, text = payload
                        self._log_to(box, text)
                    elif kind == "var":
                        var, value = payload
                        var.set(value)
                    elif kind == "done":
                        ok, msg, box_title = payload
                        self._set_busy(False, "完成" if ok else "出错")
                        for bar in self._progress_bars():
                            bar.configure(value=0)
                        self._log_to(box_title, msg if ok else f"错误：{msg}")
                        if os.environ.get("STEGOBOX_GUI_SELFTEST"):
                            # 自检模式：不弹框，把结果写进追踪日志后自动关闭
                            _trace(f"GUI 自检结束 ok={ok} msg={msg!r}")
                            self.after(300, self.destroy)
                            continue
                        try:
                            if ok:
                                messagebox.showinfo(APP_TITLE, msg)
                            else:
                                messagebox.showerror(APP_TITLE, msg)
                        except Exception:
                            pass
            except queue.Empty:
                pass
            except Exception:
                # 处理消息时出错也不能让心跳停掉
                detail = traceback.format_exc()
                _trace("_drain_queue 处理消息出错：\n" + detail)
                try:
                    self._set_busy(False, "出错")
                    self._log(f"界面内部错误（已恢复）：{detail.strip().splitlines()[-1]}")
                except Exception:
                    pass
            finally:
                try:
                    self._check_slow()
                except Exception:
                    pass
                try:
                    if self.winfo_exists():
                        self.after(120, self._drain_queue)
                except Exception:
                    pass

        def report_callback_exception(self, exc, val, tb) -> None:
            # Tk 回调里的异常默认会往 stderr 打（窗口版 stderr 是 None，打了更糟），
            # 这里统一记到追踪日志和当前页签的日志框里。
            detail = "".join(traceback.format_exception(exc, val, tb))
            _trace("Tk 回调异常：\n" + detail)
            try:
                self._log(f"界面内部错误：{val}")
            except Exception:
                pass

        def _start(self, work, box: tk.Text) -> None:
            if self.busy:
                return
            self._last_tick = time.time()
            self._slow_hint_shown = False
            self._set_busy(True, "工作中…")
            for bar in self._progress_bars():
                bar.configure(value=0)

            def runner() -> None:
                _trace("worker 线程开始")
                try:
                    ok, msg = work()
                except StegoError as exc:
                    ok, msg = False, str(exc)
                except Exception as exc:  # noqa: BLE001 - GUI 里要给用户看原因
                    ok, msg = False, f"{type(exc).__name__}: {exc}"
                    _trace("worker 线程异常：\n" + traceback.format_exc())
                _trace(f"worker 线程结束 ok={ok} msg={msg[:80]!r}")
                self._queue.put(("done", (ok, msg, box)))

            threading.Thread(target=runner, daemon=True).start()

        # ---------------- 拖拽 ----------------
        def _on_drop_event(self, event) -> None:
            """tkdnd 给出的 data 是 Tcl 列表，用 splitlist 才能正确切开带空格的路径。"""
            data = getattr(event, "data", "") or ""
            try:
                paths = list(self.tk.splitlist(data))
            except Exception:
                paths = [data]
            files = [p for p in paths if p]
            if files:
                self._on_drop(files)

        def _on_drop(self, paths: list) -> None:
            """把拖进来的文件按当前页签填到对应的框里。"""
            if self.busy:
                self.status.configure(text="正在处理中，等这一轮跑完再拖吧～")
                return
            files = [p for p in paths if os.path.exists(p)]
            if not files:
                return
            index = self.notebook.index("current")
            if index == 1:
                self._drop_to_reveal(files)
            elif index == 2:
                self._drop_to_hash(files)
            elif index == 3:
                self._drop_to_poly(files)
            else:                                  # 说明页也当隐写页处理
                if index == 4:
                    self.notebook.select(0)
                self._drop_to_hide(files)

        def _refresh_hide_out(self) -> None:
            src = self.v_hide_src.get().strip()
            cover = self.v_hide_cover.get().strip()
            if src and cover:
                self.v_hide_out.set(str(default_output(src, cover)))

        def _fill_src(self, path: str) -> None:
            """拖到「要藏的内容」框上：原样收下，图片/视频也照样当内容。"""
            self.v_hide_src.set(path)
            self._log("拖入内容：" + Path(path).name)
            self._refresh_hide_out()

        def _fill_cover(self, path: str) -> None:
            """拖到「外壳」框上：任意文件都能当外壳。"""
            if not Path(path).is_file():
                messagebox.showwarning(APP_TITLE, "「外壳」这一栏要拖一个文件，不能是文件夹。")
                return
            kind = media_kind(path) or "文件"
            self.v_hide_cover.set(path)
            size = human_size(Path(path).stat().st_size)
            self._log(f"拖入外壳：{Path(path).name}（{kind}，{size}）")
            self._refresh_hide_out()

        def _drop_to_hide(self, files: list) -> None:
            cur_src = self.v_hide_src.get().strip()
            cur_cover = self.v_hide_cover.get().strip()
            media = [p for p in files if media_kind(p)]
            others = [p for p in files if not media_kind(p)]

            if media and others:                   # 视频/图片 当外壳，其它当内容
                cover, src, rest = media[0], others[0], len(files) - 2
            elif media:
                if cur_cover and len(media) == 1:
                    cover, src, rest = cur_cover, media[0], 0   # 外壳已就位，这次拖的是要藏的东西
                else:
                    cover, src, rest = media[0], cur_src, len(media) - 1
            else:
                cover, src, rest = cur_cover, others[0], len(others) - 1

            if src:
                self.v_hide_src.set(src)
                self._log("拖入内容：" + Path(src).name)
            if cover:
                self.v_hide_cover.set(cover)
                if cover != cur_cover:
                    size = human_size(Path(cover).stat().st_size) if Path(cover).is_file() else "?"
                    self._log(f"拖入外壳：{Path(cover).name}（{media_kind(cover) or '文件'}，{size}）")
            self._refresh_hide_out()
            if rest > 0:
                self._log(f"（一次只处理一组，另外 {rest} 个先忽略了）")
            if not cover:
                self._log("还没选外壳：想藏图片/视频的话，把它拖到「外壳」框里，"
                          "或者先选好外壳再拖内容喵。")

        def _drop_to_reveal(self, files: list) -> None:
            path = files[0]
            if not Path(path).is_file():
                messagebox.showwarning(APP_TITLE, "这里要拖一个隐写文件（不能是文件夹）。")
                return
            self.v_rev_src.set(path)
            self.v_rev_out.set(str(Path(path).parent / "revealed"))
            self.v_rev_pw.set("")                  # 换了文件就清掉旧密码
            self._log("拖入：" + Path(path).name)
            self._peek_reveal(path)

        def _drop_to_hash(self, files: list) -> None:
            path = files[0]
            if not Path(path).is_file():
                messagebox.showwarning(APP_TITLE, "这里要拖一个文件（不能是文件夹）。")
                return
            self.v_hash_file.set(path)
            self._peek_hash()

        def _new_tab(self, index: int):
            """建一个页签页（点阵背景 + 内层内容）。"""
            tab = tk.Frame(self.notebook.body, bg=self.pal["bg"],
                           padx=self.pal["pad"], pady=self.pal["pad"])
            dots = DotBackground(tab, self.pal, seed=index)
            dots.place(x=0, y=0, relwidth=1, relheight=1)   # 先放，保证在最底层
            self._dots.append(dots)
            self.notebook.add(tab, text=self.ui_cfg["tab_titles"][index])
            return tab

        def _dots_frame(self, parent, seed: int = 0) -> tk.Frame:
            """带点阵底的小容器。

            tk.Frame 是不透明的，直接盖上去会挡住背景那层点阵，看着就是一块纯色。
            这里给它也垫一层 DotBackground，视觉上就和整页连成一片了。
            """
            frame = tk.Frame(parent, bg=self.pal["bg"])
            dots = DotBackground(frame, self.pal, seed=seed)
            dots.place(x=0, y=0, relwidth=1, relheight=1)
            self._dots.append(dots)
            # Configure 那会儿窗口还没落位，算出来的原点会偏；
            # 等布局稳定后再补画一次，点阵才能和整页的网格接上
            frame.after(160, dots.redraw)
            return frame

        # ---------------- 页签 1：隐写 ----------------
        def _build_hide_tab(self) -> None:
            tab = self._new_tab(0)
            tab.columnconfigure(1, weight=1)
            tab.rowconfigure(6, weight=1)

            self.v_hide_src = tk.StringVar()
            self.v_hide_cover = tk.StringVar()
            self.v_hide_out = tk.StringVar()
            self.v_hide_pw = tk.StringVar()
            self.v_hide_pw_show = tk.BooleanVar(value=False)
            self.v_hide_mode = tk.StringVar(value=ENC_MODE_SHORT[ENC_MODE_STD])

            self._path_row(tab, 0, "隐藏文件", self.v_hide_src, self._pick_hide_src,
                           on_drop=self._fill_src)
            self._path_row(tab, 1, "外壳", self.v_hide_cover, self._pick_cover,
                           on_drop=self._fill_cover)
            self._path_row(tab, 2, "输出位置", self.v_hide_out, self._pick_hide_out,
                           button="选择文件夹…")
            self._password_row(tab, 3, "密码", self.v_hide_pw, self.v_hide_pw_show,
                               build_extra=self._mode_extra)

            # 提示贴着「加密方式」下拉框走：右对齐、只占右半边，不再横贯整行
            # 颜色取 fg 与 muted 的中间值：比正文浅一点，又比次要文字清楚
            self.lbl_hide_hint = self._label(
                tab, "", fg=_mix(self.pal["fg"], self.pal["muted"], 0.75),
                bold=True, size_delta=1,
                wraplength=760, justify="right")
            self.lbl_hide_hint.grid(row=4, column=1, columnspan=2, sticky="e",
                                    padx=(0, 8), pady=(7, 7))
            self._refresh_mode_hint()

            actions = self._dots_frame(tab, seed=4)
            actions.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(4, 8))
            self.btn_hide = RoundButton(actions, text="开始隐写", palette=self.pal,
                                        primary=True, width=140, command=self._do_hide)
            self.btn_hide.pack(side="left")
            self.pb_hide = RoundProgress(actions, palette=self.pal)
            self.pb_hide.pack(side="left", fill="x", expand=True, padx=14, ipady=0)

            self.log_hide = self._log_box(tab, 6)

        def _refresh_mode_hint(self) -> None:
            mode = enc_mode_from_label(self.v_hide_mode.get())
            tip = {
                ENC_MODE_STD: "普通快捷，但不防明文攻击",
                ENC_MODE_AES: "没有密码的话就穷举吧，真的…",
                ENC_MODE_7Z: "加密内容文件名，什-么-都-看-不-到",
                ENC_MODE_LEGACY: "本工具 ONLY 哦~",
            }.get(mode, "")
            box = getattr(self, "lbl_hide_hint", None)
            if box is None:
                return
            box.configure(text=tip)

        def _pick_hide_src(self) -> None:
            path = filedialog.askopenfilename(title="选择要隐藏的文件")
            if not path:
                path = filedialog.askdirectory(title="或选择要隐藏的文件夹")
            if not path:
                return
            self.v_hide_src.set(path)
            cover = self.v_hide_cover.get()
            if cover:
                self.v_hide_out.set(str(default_output(path, cover)))
            self._log("已选择内容：" + Path(path).name)

        def _pick_cover(self) -> None:
            types = [
                ("视频 / 图片", "*.mp4 *.mkv *.mov *.avi *.flv *.webm *.m4v *.ts"),
                ("视频", "*.mp4 *.mkv *.mov *.avi *.flv *.webm *.m4v"),
                ("图片", "*.jpg *.jpeg *.png *.webp *.gif *.bmp"),
                ("所有文件", "*.*"),
            ]
            path = filedialog.askopenfilename(title="选择外壳文件", filetypes=types)
            if not path:
                return
            kind = media_kind(path) or "文件"
            self.v_hide_cover.set(path)
            src = self.v_hide_src.get()
            if src:
                self.v_hide_out.set(str(default_output(src, path)))
            self._log(f"已选择外壳：{Path(path).name}（{kind}，{human_size(Path(path).stat().st_size)}）")

        def _pick_hide_out(self) -> None:
            """选「存到哪个文件夹」，文件名由本工具自动算。

            故意不用系统的「另存为」对话框：它对「视频 / 文档 / 桌面」这类
            用户文件夹经常误判成“没有权限在此位置中保存文件”（其实账户是有
            完全控制权的），而「选择文件夹」对话框只浏览、不做写入检查，绕得开。
            """
            cover = self.v_hide_cover.get().strip()
            src = self.v_hide_src.get().strip()
            suffix = Path(cover).suffix if cover else ".mp4"
            current = self.v_hide_out.get().strip()

            if current:
                initial = Path(current).parent
                name = Path(current).name
            elif src:
                initial = Path(src).parent
                name = f"{Path(src).stem}_hidden{suffix}"
            else:
                initial = _user_home() or Path.cwd()
                name = f"output_hidden{suffix}"

            try:
                initial.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            directory = filedialog.askdirectory(
                title="选择输出位置（文件名会自动生成）",
                initialdir=str(initial),
            )
            if not directory:
                return
            target = Path(directory) / name
            if target.suffix.lower() != suffix.lower():
                target = target.with_suffix(suffix.lower())
            self.v_hide_out.set(str(target))
            self._log(f"输出位置：{target.parent}")

        def _do_hide(self) -> None:
            src = self.v_hide_src.get().strip()
            cover = self.v_hide_cover.get().strip()
            if not src or not Path(src).exists():
                messagebox.showwarning(APP_TITLE, "先选一个要隐藏的文件或文件夹吧。")
                return
            if not cover or not Path(cover).is_file():
                messagebox.showwarning(APP_TITLE, "再选一个外壳文件。")
                return
            out = self.v_hide_out.get().strip() or None
            password = self.v_hide_pw.get()  # Tk 变量只能在主线程读
            enc_mode = enc_mode_from_label(self.v_hide_mode.get())
            box = self.log_hide

            enc = bool(password)
            cut_pack, cut_enc = (35, 55) if enc else (50, 50)
            stage_seen = [""]

            def prog(done: int, total: int) -> None:
                """除了进度条，顺便把“现在在干什么”写到状态栏，免得看起来像卡死。"""
                pct = int(done * 100 / total) if total else 0
                self._queue.put(("progress", pct))
                stage = ("正在打包内容…" if pct < cut_pack else
                         ("正在加密内容…" if enc and pct < cut_enc else "正在写入外壳…"))
                if stage != stage_seen[0]:
                    stage_seen[0] = stage
                    self._queue.put(("status", stage))

            def work():
                # 先报个平安：统计大量文件（尤其是云盘占位文件）可能要等一会儿
                self._queue.put(("status", "正在统计文件…"))
                self._queue.put(("log", (box, "开始处理，请稍候…")))
                info = hide(src, cover, out, prog, password=password or None,
                            enc_mode=enc_mode)
                if out and str(info["out"]) != str(out):
                    # 输出目录被系统保护，程序自动改存了：把界面上的路径也改过来
                    self._queue.put(("var", (self.v_hide_out, str(info["out"]))))
                    self._queue.put(("log", (box, f"输出位置已自动改为：{info['out']}")))
                msg = (
                    f"隐写完成！\n\n输出：{info['out']}\n"
                    f"外壳：{info['cover_kind']}（{human_size(info['cover_size'])}）\n"
                    f"内容：{info['files']} 个文件，原始 {human_size(info['raw_size'])}\n"
                    f"成品：{human_size(info['out_size'])}（体积比 {info['ratio']:.2f}x）"
                )
                if info["warning"]:
                    msg += f"\n\n⚠ {info['warning']}"
                mode = info.get("enc_mode", "")
                if mode in (ENC_MODE_STD, ENC_MODE_AES):
                    how = "标准 ZIP 密码" if mode == ENC_MODE_STD else "AES-256"
                    msg += (f"\n\n已用 {how} 加密：改后缀为 .zip 后用 WinRAR 等解压软件打开，"
                            f"输入密码即可。")
                elif mode == ENC_MODE_7Z:
                    msg += ("\n\n已用「7z · 加密文件名」加密压缩包的内容信息。\n"
                            "改后缀为 .zip 后两次解压并输入密码即可；\n"
                            "  · 或者用本工具「② 解除隐写」一步到位。")
                elif mode == ENC_MODE_LEGACY:
                    msg += ("\n\n已用旧式加密块加密：只有本工具的「解除隐写」功能可解。")
                else:
                    msg += "\n\n解压提示：改后缀为 .zip 后用 WinRAR 等解压软件打开即可。"
                return True, msg

            self._start(work, self.log_hide)

        # ---------------- 页签 2：解除隐写 ----------------
        def _build_reveal_tab(self) -> None:
            tab = self._new_tab(1)
            tab.columnconfigure(1, weight=1)
            tab.rowconfigure(7, weight=1)

            self.v_rev_src = tk.StringVar()
            self.v_rev_out = tk.StringVar()
            self.v_rev_pw = tk.StringVar()
            self.v_rev_pw_show = tk.BooleanVar(value=False)
            self.v_rev_rename = tk.BooleanVar(value=True)

            self._path_row(tab, 0, "隐写文件", self.v_rev_src, self._pick_rev_src,
                           on_drop=lambda p: self._drop_to_reveal([p]))
            self._path_row(tab, 1, "提取到目录", self.v_rev_out, self._pick_rev_out,
                           button="选择文件夹…")
            self._password_row(tab, 2, "密码（没加密可留空）", self.v_rev_pw, self.v_rev_pw_show)
            RoundCheck(tab, text="跳过同名文件（不覆盖）",
                       variable=self.v_rev_rename, palette=self.pal).grid(
                row=3, column=1, columnspan=2, sticky="w", padx=8, pady=(2, 4))

            actions = tk.Frame(tab, bg=self.pal["bg"])
            actions.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(4, 0))
            self.btn_reveal = RoundButton(actions, text="开始提取", palette=self.pal,
                                          primary=True, width=140, command=self._do_reveal)
            self.btn_reveal.pack(side="left")
            self.pb_reveal = RoundProgress(actions, palette=self.pal)
            self.pb_reveal.pack(side="left", fill="x", expand=True, padx=14)

            self.log_reveal = self._log_box(tab, 7)
            # 说明里写的是「拖进下方日志区」，所以日志区也得能接住文件
            self._make_drop_target(
                self.log_reveal, lambda p: self._drop_to_reveal([p]))

        def _pick_rev_src(self) -> None:
            types = [
                ("视频 / 图片", "*.mp4 *.mkv *.mov *.avi *.flv *.webm *.jpg *.jpeg *.png *.webp *.gif"),
                ("所有文件", "*.*"),
            ]
            path = filedialog.askopenfilename(title="选择隐写文件", filetypes=types)
            if path:
                self.v_rev_src.set(path)
                self.v_rev_out.set(str(Path(path).parent / "revealed"))
                self.v_rev_pw.set("")           # 换了文件就清掉旧密码
                self._log("已选择：" + Path(path).name)
                self._peek_reveal(path)

        def _pick_rev_out(self) -> None:
            path = filedialog.askdirectory(title="选择提取到的目录")
            if path:
                self.v_rev_out.set(path)

        def _do_reveal(self) -> None:
            src = self.v_rev_src.get().strip()
            if not src or not Path(src).is_file():
                messagebox.showwarning(APP_TITLE, "先选一个隐写文件吧。")
                return
            out = self.v_rev_out.get().strip() or None
            rename = bool(self.v_rev_rename.get())  # Tk 变量只能在主线程读
            password = self.v_rev_pw.get() or None

            def work():
                info = reveal(src, out, rename=rename, progress=self._progress,
                              password=password)
                if out and str(info["out_dir"]) != str(out):
                    self._queue.put(("var", (self.v_rev_out, str(info["out_dir"]))))
                    self._queue.put(("log", (self.log_reveal,
                                             f"提取目录已自动改为：{info['out_dir']}")))
                lines = [f"提取完成，共 {len(info['files'])} 个文件：", str(info["out_dir"]), ""]
                lines += [f"  • {p.name}" for p in info["files"][:12]]
                if len(info["files"]) > 12:
                    lines.append(f"  … 还有 {len(info['files']) - 12} 个")
                if info["trailing"]:
                    lines.append("")
                    lines.append(f"（隐藏数据之后还有 {info['trailing']} 字节，已忽略）")
                if info.get("warning"):
                    lines.append("")
                    lines.append(f"⚠ {info['warning']}")
                return True, "\n".join(lines)

            self._start(work, self.log_reveal)

        # ---------------- 页签 3：哈希修改器 ----------------
        def _build_hash_tab(self) -> None:
            tab = self._new_tab(2)
            tab.columnconfigure(1, weight=1)
            tab.rowconfigure(7, weight=1)

            self.v_hash_file = tk.StringVar()
            self.v_hash_n = tk.StringVar(value="1")

            self._path_row(tab, 0, "要处理的文件", self.v_hash_file, self._pick_hash_file,
                           on_drop=lambda p: self._drop_to_hash([p]))

            gap = self.pal["gap"]
            self._label(tab, "追加随机字节").grid(row=1, column=0, sticky="w", pady=gap)
            spin = RoundSpin(tab, from_=1, to=MAX_HASH_BYTES,
                             textvariable=self.v_hash_n, palette=self.pal, width=120)
            spin.grid(row=1, column=1, sticky="w", padx=8, pady=gap)

            actions = tk.Frame(tab, bg=self.pal["bg"])
            actions.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 0))
            self.btn_hash = RoundButton(actions, text="修改哈希", palette=self.pal,
                                        primary=True, width=140, command=self._do_hash)
            self.btn_hash.pack(side="left")
            self.pb_hash = RoundProgress(actions, palette=self.pal)
            self.pb_hash.pack(side="left", fill="x", expand=True, padx=14)

            self.log_hash = self._log_box(tab, 7)

        def _pick_hash_file(self) -> None:
            path = filedialog.askopenfilename(title="选择要修改哈希的文件")
            if path:
                self.v_hash_file.set(path)
                self._peek_hash()

        def _peek_reveal(self, path: str) -> None:
            """只看不动：选中文件就先说说里面有什么，不解压、不改原文件。

            走的是 inspect()：从文件尾找 ZIP 的目录记录（EOCD）反推压缩包范围，
            全程只 read + seek，对着几 GB 的视频也是秒出。
            """
            try:
                info = inspect(path)
            except StegoError:
                self._log_to(self.log_reveal, "这个文件里没找到藏起来的数据。")
                return
            except Exception:  # noqa: BLE001
                return                      # 检查失败不影响正常提取，安静跳过
            self._log_to(self.log_reveal,
                         f"{Path(path).name}（{human_size(info['size'])}）")
            entries = info["entries"]
            if entries:
                shown = "、".join(entries[:6])
                if len(entries) > 6:
                    shown += f" 等 {len(entries)} 个"
                self._log_to(self.log_reveal, f"  藏着：{shown}")
            elif info["encrypted"]:
                self._log_to(self.log_reveal, "  确认藏有数据，但已加密需要密码")
            if info["encrypted"]:
                mode = info["enc_mode"]
                self._log_to(self.log_reveal,
                             f"  加密方式：{ENC_MODE_LABELS.get(mode, mode)}")
            else:
                self._log_to(self.log_reveal, "  未加密，改后缀为 .zip 就能直接解压")
            if info["trailing"]:
                self._log_to(self.log_reveal,
                             f"  尾部多了 {info['trailing']} 字节（被追加过）")
            else:
                self._log_to(self.log_reveal, "  尾部干净，没被追加过")

        def _peek_hash(self) -> None:
            path = self.v_hash_file.get().strip()
            if not path or not Path(path).is_file():
                messagebox.showwarning(APP_TITLE, "先选一个文件吧。")
                return
            digests = file_digests(path)
            name = Path(path).name
            size = human_size(Path(path).stat().st_size)
            self._log_to(self.log_hash, f"{name}（{size}）")
            self._log_to(self.log_hash, f"  MD5    {digests['md5']}")
            self._log_to(self.log_hash, f"  SHA256 {digests['sha256']}")

        def _do_hash(self) -> None:
            path = self.v_hash_file.get().strip()
            if not path or not Path(path).is_file():
                messagebox.showwarning(APP_TITLE, "先选一个文件吧。")
                return
            try:
                n = int(self.v_hash_n.get())
            except ValueError:
                messagebox.showwarning(APP_TITLE, "追加字节数必须要是整数呢。")
                return

            def work():
                info = modify_hash(path, n, self._progress)
                msg = (
                    f"哈希已修改（末尾追加 {info['appended']} 个随机字节）\n\n"
                    f"体积：{human_size(info['size_before'])} → {human_size(info['size_after'])}\n\n"
                    f"MD5 前：{info['before']['md5']}\n"
                    f"MD5 后：{info['after']['md5']}"
                )
                return True, msg

            self._start(work, self.log_hash)

        # ---------------- 页签 4：多面体 ----------------
        def _refresh_poly_out(self) -> None:
            """输出名跟着第一个面走：成品是「主身份」那种格式。"""
            first = self.v_poly_faces[0].get().strip()
            if not first:
                return
            parent = Path(first).parent
            self.v_poly_out.set(str(parent / f"{Path(first).stem}_polyhedron{Path(first).suffix.lower()}"))

        def _fill_poly_face(self, idx: int, path: str) -> None:
            if not Path(path).is_file():
                messagebox.showwarning(APP_TITLE, "这一栏要放一个文件，不能是文件夹。")
                return
            self.v_poly_faces[idx].set(path)
            kind = FACE_LABEL.get(_face_kind(Path(path)), "文件")
            self._log(f"文件{idx + 1}：{Path(path).name}（{kind}）")
            self._refresh_poly_out()

        def _poly_pick_face(self, idx: int) -> None:
            path = filedialog.askopenfilename(title=f"选择第 {idx + 1} 个面")
            if not path:
                return
            self._fill_poly_face(idx, path)

        def _poly_pick_out(self) -> None:
            first = self.v_poly_faces[0].get().strip()
            suffix = Path(first).suffix if first else ".png"
            current = self.v_poly_out.get().strip()
            initial = Path(current).parent if current else (
                Path(first).parent if first else (_user_home() or Path.cwd()))
            name = Path(current).name if current else f"polyhedron{suffix}"
            try:
                initial.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            directory = filedialog.askdirectory(
                title="选择输出位置（文件名会自动生成）", initialdir=str(initial))
            if not directory:
                return
            target = Path(directory) / name
            if target.suffix.lower() != suffix.lower():
                target = target.with_suffix(suffix.lower())
            self.v_poly_out.set(str(target))
            self._log(f"输出位置：{target.parent}")

        def _drop_to_poly(self, files: list) -> None:
            """拖到多面体页：按顺序填进还空着的面槽。"""
            slots = [i for i, v in enumerate(self.v_poly_faces) if not v.get().strip()]
            if not slots:
                self._log("五个面都放满了……")
                return
            for path, idx in zip(files, slots):
                if Path(path).is_file():
                    self._fill_poly_face(idx, path)

        def _build_poly_tab(self) -> None:
            tab = self._new_tab(3)
            tab.columnconfigure(1, weight=1)

            self.v_poly_faces = [tk.StringVar() for _ in range(5)]
            self.v_poly_out = tk.StringVar()

            for i, var in enumerate(self.v_poly_faces):
                title = f"文件{i + 1}" + ("（主身份）" if i == 0 else "")
                self._path_row(
                    tab, i, title, var,
                    command=(lambda idx=i: self._poly_pick_face(idx)),
                    on_drop=(lambda path, idx=i: self._fill_poly_face(idx, path)))

            self._path_row(tab, 5, "输出位置", self.v_poly_out, self._poly_pick_out,
                           button="选择文件夹…")


            actions = tk.Frame(tab, bg=self.pal["bg"])
            actions.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(4, 0))
            self.btn_poly = RoundButton(actions, text="生成多面体", palette=self.pal,
                                        primary=True, width=150,
                                        command=self._do_polyglot)
            self.btn_poly.pack(side="left")
            self.pb_poly = RoundProgress(actions, palette=self.pal)
            self.pb_poly.pack(side="left", fill="x", expand=True, padx=14)

            tab.rowconfigure(8, weight=1)
            self.log_poly = self._log_box(tab, 8, height=8)

        def _refresh_poly_append(self) -> None:
            if not hasattr(self, "lbl_poly_append"):
                return
            if not self.poly_append:
                text = "未加（图 / 音频 / PDF 都能整段接进来）"
            else:
                names = "、".join(Path(p).name for p in self.poly_append)
                if len(names) > 46:
                    names = names[:44] + "…"
                text = f"已追加 {len(self.poly_append)} 个：{names}"
            self.lbl_poly_append.configure(text=text)

        def _poly_mode_extra(self, line) -> None:
            """多面体页的密码行右侧接「加密方式 + 下拉」。"""
            self.cb_poly_mode = RoundCombo(
                line,
                values=[ENC_MODE_SHORT[m] for m in
                        (ENC_MODE_STD, ENC_MODE_AES, ENC_MODE_7Z, ENC_MODE_LEGACY)],
                textvariable=self.v_poly_mode, palette=self.pal, width=214)
            self.cb_poly_mode.pack(side="right")
            self._label(line, "加密方式").pack(side="right", padx=(16, 8))

        def _do_polyglot(self) -> None:
            picked = [v.get().strip() for v in self.v_poly_faces]
            files = [f for f in picked if f]
            if len(files) < 2:
                messagebox.showwarning(
                    APP_TITLE,
                    "至少放两个文件：第一个是双击打开的主身份，后面每多一个就多一个面。")
                return
            for path in files:
                if not Path(path).is_file():
                    messagebox.showwarning(APP_TITLE, f"找不到文件：{path}")
                    return
            out = self.v_poly_out.get().strip() or None
            box = self.log_poly

            def prog(done: int, total: int) -> None:
                pct = int(done * 100 / total) if total else 0
                self._queue.put(("progress", pct))
                self._queue.put(("status", "正在缝合…"))

            def work():
                self._queue.put(("status", "正在统计文件…"))
                self._queue.put(("log", (box, "开始处理，请稍候…")))
                info = build_faces(files, out, prog)
                if out and str(info["out"]) != str(out):
                    self._queue.put(("var", (self.v_poly_out, str(info["out"]))))
                lines = [f"多面体做好了！\n\n输出：{info['out']}", "",
                         "更改后缀名以变为不同内容的文件："]
                for name, suffix, kind in info["faces"]:
                    lines.append(f"  {suffix:<7} → {FACE_LABEL.get(kind, '文件')}（{name}）")
                lines += ["", f"成品：{human_size(info['out_size'])}"]
                if info["warnings"]:
                    lines += ["", "⚠ " + "；".join(info["warnings"])]
                return True, "\n".join(lines)

            self._start(work, box)

        # ---------------- 页签 5：说明 ----------------
        def _build_about_tab(self) -> None:
            tab = self._new_tab(5)
            panel = RoundPanel(tab, palette=self.pal, padding=6, height=400)
            panel.pack(fill="both", expand=True)
            dark = _is_dark(self.ui_cfg["bg"])
            # 用 char 折行：Tk 的 word 折行对纯中文几乎失效（没空格就当一个词，整段溢出被裁），
            # 代价是偶尔会把英文单词拦腰拆断，比中文排版崩掉轻
            text = tk.Text(panel.inner, wrap="char", relief="flat", bd=0,
                           bg="#2b3340" if dark else self.pal["card"],
                           fg="#e8edf3" if dark else self.pal["fg"],
                           insertbackground="#e8edf3" if dark else self.pal["fg"],
                           font=self._font(), padx=16, pady=14,
                           # 说明页比日志区密得多，行间留点气
                           spacing1=6, spacing2=5, spacing3=6)
            text.pack(fill="both", expand=True)
            text.insert("1.0", ABOUT_TEXT)
            text.configure(state="disabled")
            self._about_text = text
            # 说明页不进 _logs：那股逻辑是给日志框用的（浅色主题会刷成纯白），
            # 说明页该跟卡片同色，换主题时在 _apply_theme 里单独刷

        # ---------------- 页签 6：界面 ----------------
        def _build_ui_tab(self) -> None:
            """可视化改外观：配色、字体、窗口大小、页签名，改完即时预览。"""
            tab = self._new_tab(4)
            tab.columnconfigure(1, weight=1)

            cfg = self.ui_cfg
            self.ui_v_accent = tk.StringVar(value=cfg["accent"])
            self.ui_v_bg = tk.StringVar(value=cfg["bg"])
            self.ui_v_muted = tk.StringVar(value=cfg["muted"])
            self.ui_v_header = tk.StringVar(value=cfg["header_text"])
            self.ui_v_font = tk.StringVar(value=cfg["font_family"])
            self.ui_v_size = tk.StringVar(value=str(cfg["font_size"]))
            self.ui_v_w = tk.StringVar(value=str(cfg["window_w"]))
            self.ui_v_h = tk.StringVar(value=str(cfg["window_h"]))
            self.ui_v_radius = tk.StringVar(value=str(cfg["radius"]))
            self.ui_v_pad = tk.StringVar(value=str(cfg["pad"]))
            self.ui_v_gap = tk.StringVar(value=str(cfg["gap"]))
            self.ui_v_btn = tk.StringVar(value=str(cfg["btn_h"]))
            self.ui_v_field = tk.StringVar(value=str(cfg["field_h"]))
            self.ui_v_titles = [tk.StringVar(value=t) for t in cfg["tab_titles"]]

            presets = self._dots_frame(tab, seed=4)
            presets.grid(row=0, column=0, columnspan=3, sticky="w", pady=(2, 14))
            self._label(presets, "主题预设", fg=self.pal["muted"]).grid(
                row=0, column=0, sticky="w", padx=(0, 10))
            for index, (name, preset) in enumerate(UI_PRESETS.items()):
                RoundButton(presets, text=name, palette=self.pal, width=92,
                            command=lambda p=preset: self._ui_preset(p)
                            ).grid(row=0, column=index + 1, padx=3)

            row = 1
            colors = self._dots_frame(tab, seed=4)
            colors.grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 2))
            for index, (label, var) in enumerate((("主色调", self.ui_v_accent),
                                                  ("背景色", self.ui_v_bg),
                                                  ("次要文字", self.ui_v_muted),
                                                  ("顶部小字", self.ui_v_header))):
                r, c = divmod(index, 2)
                self._ui_color_cell(colors, r, c, label, var)
            row += 1

            fonts = self._dots_frame(tab, seed=4)
            fonts.grid(row=row, column=0, columnspan=3, sticky="w", pady=12)
            # 字体已定死（SimSun），这一项就没有选项可给了，直接不放控件
            self._label(fonts, "字号", fg=self.pal["muted"]).pack(side="left")
            RoundSpin(fonts, from_=8, to=20, textvariable=self.ui_v_size,
                      palette=self.pal, width=80,
                      command=self._ui_preview).pack(side="left", padx=(8, 16))
            self._label(fonts, "窗口", fg=self.pal["muted"]).pack(side="left")
            RoundSpin(fonts, from_=640, to=2400, textvariable=self.ui_v_w,
                      palette=self.pal, width=92,
                      command=self._ui_preview).pack(side="left", padx=(8, 4))
            self._label(fonts, "×", fg=self.pal["muted"]).pack(side="left")
            RoundSpin(fonts, from_=480, to=1600, textvariable=self.ui_v_h,
                      palette=self.pal, width=92,
                      command=self._ui_preview).pack(side="left", padx=(4, 0))
            row += 1

            shape = self._dots_frame(tab, seed=4)
            shape.grid(row=row, column=0, columnspan=3, sticky="w", pady=10)
            self._label(shape, "布局", fg=self.pal["muted"]).grid(
                row=0, column=0, rowspan=2, sticky="w", padx=(0, 8))
            for index, (text, var, lo, hi) in enumerate(
                    (("圆角", self.ui_v_radius, 0, 24),
                     ("边距", self.ui_v_pad, 4, 32),
                     ("行距", self.ui_v_gap, 2, 20),
                     ("按钮高度", self.ui_v_btn, 24, 56),
                     ("输入框高度", self.ui_v_field, 24, 56))):
                r, c = divmod(index, 3)
                self._label(shape, text, fg=self.pal["muted"]).grid(
                    row=r, column=c * 2 + 1, sticky="w", padx=(10, 0), pady=2)
                RoundSpin(shape, from_=lo, to=hi, textvariable=var, palette=self.pal,
                          width=78, command=self._ui_preview).grid(
                    row=r, column=c * 2 + 2, sticky="w", padx=(5, 0), pady=2)
            row += 1

            titles = self._dots_frame(tab, seed=4)
            titles.grid(row=row, column=0, columnspan=3, sticky="ew", pady=10)
            # 一行六个；窗口窄的时候让格子按"字有多长"伸缩，而不是均分
            for index, var in enumerate(self.ui_v_titles):
                RoundEntry(titles, textvariable=var, palette=self.pal,
                           width=120).grid(row=0, column=index, padx=2,
                                           sticky="ew")
            for c in range(len(self.ui_v_titles)):
                titles.columnconfigure(c, weight=1)
            row += 1

            actions = tk.Frame(tab, bg=self.pal["bg"])
            # 不给列加 weight，也不 sticky="ew"：这一行只包住按钮，
            # 右边空出来让点阵透过去，免得横着一条纯色把背景切断
            actions.grid(row=row, column=0, columnspan=3, sticky="w", pady=(14, 4))
            self.ui_v_pulse = tk.BooleanVar(value=bool(cfg.get("pulse", False)))
            RoundCheck(actions, text="点阵呼吸动画", variable=self.ui_v_pulse,
                       palette=self.pal).grid(row=0, column=3, sticky="w",
                                              padx=(18, 0))
            self.ui_v_pulse.trace_add("write", lambda *_: self._ui_preview())
            for col, (btn_text, btn_cmd) in enumerate((
                    ("保存生效", self._ui_save),
                    ("配置目录", self._ui_open_folder),
                    ("恢复默认", self._ui_reset))):
                RoundButton(actions, text=btn_text, palette=self.pal,
                            primary=(col == 0), width=253,
                            command=btn_cmd).grid(
                    row=0, column=col, sticky="w",
                    padx=(0, 12 if col < 2 else 0))
            # 按钮行给足高度：窗口矮的时候 grid 会把这行压扁，
            # Canvas 一矮，圆角矩形下半截就被裁掉，看着像「按钮只剩上半」。
            tab.rowconfigure(row, minsize=self.pal["btn_h"] + 26)
            row += 1

            tab.rowconfigure(row, weight=1, minsize=200)
            self.log_ui = self._log_box(tab, row, height=9)
            self._log_to(self.log_ui, "改完点「保存生效」才生效；点阵呼吸关掉能省电；增删控件要改代码。")
            self._log_to(self.log_ui, f"配置文件：{ui_config_path()}")

        # ---- 界面页签用到的小工具 ----
        def _ui_swatch(self, var: tk.StringVar, swatch) -> None:
            try:
                swatch.configure(bg=var.get())
            except tk.TclError:
                pass

        def _ui_color_cell(self, parent, r: int, c: int, label: str,
                           var: tk.StringVar) -> None:
            """2×2 摆颜色：每格 = 标签 + 色块 + 色值 + 选颜色按钮。"""
            cell = tk.Frame(parent, bg=self.pal["bg"])
            cell.grid(row=r, column=c, sticky="w", padx=(0, 12), pady=6)
            self._label(cell, label, fg=self.pal["muted"]).pack(side="left")
            swatch = tk.Canvas(cell, width=24, height=22, highlightthickness=0,
                               bg=self.pal["bg"], cursor="hand2")
            swatch.pack(side="left", padx=(6, 4))

            def paint(value, canvas=swatch):
                canvas.delete("all")
                try:
                    canvas.create_rectangle(1, 1, 21, 19, fill=value,
                                            outline=self.pal["border"])
                except tk.TclError:
                    pass

            paint(var.get())
            swatch.bind("<Button-1>",
                        lambda _e, v=var, p=paint: self._ui_pick_preview(v, p))
            RoundEntry(cell, textvariable=var, palette=self.pal, width=150).pack(
                side="left", padx=4)

        def _ui_color_row(self, parent, row: int, label: str, var: tk.StringVar) -> int:
            self._label(parent, label, fg=self.pal["muted"]).grid(
                row=row, column=0, sticky="w", pady=4)
            holder = tk.Frame(parent, bg=self.pal["bg"])
            holder.grid(row=row, column=1, sticky="w", padx=8, pady=4)
            swatch = tk.Canvas(holder, width=26, height=24, highlightthickness=0,
                               bg=self.pal["bg"])
            swatch.pack(side="left")

            def paint(value, canvas=swatch):
                canvas.delete("all")
                try:
                    canvas.create_rectangle(1, 1, 25, 23, fill=value,
                                            outline=self.pal["border"])
                except tk.TclError:
                    pass

            paint(var.get())
            RoundEntry(holder, textvariable=var, palette=self.pal, width=130).pack(
                side="left", padx=6)
            RoundButton(holder, text="选颜色…", palette=self.pal, width=124,
                        command=lambda v=var, s=swatch, p=paint: self._ui_pick_preview(v, p)
                        ).pack(side="left")
            var.trace_add("write", lambda *_a, v=var, p=paint: p(v.get()))
            return row + 1

        def _ui_pick_preview(self, var: tk.StringVar, paint) -> None:
            color = colorchooser.askcolor(color=var.get(), title="选一个颜色")[1]
            if color:
                var.set(color)
                try:
                    paint(color)
                except tk.TclError:
                    pass

        def _ui_pick(self, var: tk.StringVar, swatch) -> None:
            try:
                chosen = colorchooser.askcolor(color=var.get(), parent=self)[1]
            except tk.TclError:
                chosen = None
            if chosen:
                var.set(chosen)
                self._ui_swatch(var, swatch)

        def _ui_preset(self, preset: dict) -> None:
            # 预设没写死的颜色要清掉，否则模板粉的 field/fg 会被带到深色主题里
            for key in ("field", "card", "btn_bg", "border", "fg"):
                self.ui_cfg.pop(key, None)
            preset = {k: v for k, v in preset.items() if k != "pulse"}
            self.ui_cfg.update(preset)          # 预设固定下来的颜色直接进配置
            self.ui_v_accent.set(preset["accent"])
            self.ui_v_bg.set(preset["bg"])
            self.ui_v_muted.set(preset["muted"])
            self.ui_v_header.set(preset["header_text"])
            self._ui_preview()

        @staticmethod
        def _ui_color(value: str, fallback: str) -> str:
            """只认 #RGB / #RRGGBB，其它（空串、写错、乱填）一律退回原值。"""
            value = (value or "").strip()
            body = value[1:] if value.startswith("#") else ""
            if len(body) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in body):
                return value
            return fallback

        @staticmethod
        def _ui_int(text: str, fallback: int) -> int:
            try:
                return int(str(text).strip())
            except ValueError:
                return fallback

        def _ui_collect(self) -> dict:
            base = dict(UI_DEFAULTS)
            base.update(self.ui_cfg)
            base["accent"] = self._ui_color(self.ui_v_accent.get(), base["accent"])
            base["bg"] = self._ui_color(self.ui_v_bg.get(), base["bg"])
            base["muted"] = self._ui_color(self.ui_v_muted.get(), base["muted"])
            base["header_text"] = self._ui_color(self.ui_v_header.get(), base["header_text"])
            base["font_family"] = self.ui_v_font.get() or base["font_family"]
            base["font_size"] = min(20, max(8, self._ui_int(self.ui_v_size.get(),
                                                             base["font_size"])))
            base["window_w"] = min(2400, max(640, self._ui_int(self.ui_v_w.get(),
                                                               base["window_w"])))
            base["window_h"] = min(1600, max(480, self._ui_int(self.ui_v_h.get(),
                                                               base["window_h"])))
            base["radius"] = min(24, max(0, self._ui_int(self.ui_v_radius.get(),
                                                         base["radius"])))
            base["pad"] = min(32, max(4, self._ui_int(self.ui_v_pad.get(), base["pad"])))
            base["gap"] = min(20, max(2, self._ui_int(self.ui_v_gap.get(), base["gap"])))
            base["btn_h"] = min(56, max(24, self._ui_int(self.ui_v_btn.get(),
                                                         base["btn_h"])))
            base["field_h"] = min(56, max(24, self._ui_int(self.ui_v_field.get(),
                                                           base["field_h"])))
            base["pulse"] = bool(self.ui_v_pulse.get())
            defaults = UI_DEFAULTS["tab_titles"]
            base["tab_titles"] = [
                (var.get().strip() or defaults[i])
                for i, var in enumerate(self.ui_v_titles)
            ]
            return base

        def _ui_fill(self, cfg: dict) -> None:
            # 填控件期间别触发预览，否则会拿半填状态把 cfg 覆盖掉
            self._ui_filling = True
            try:
                self.ui_v_accent.set(cfg["accent"])
                self.ui_v_bg.set(cfg["bg"])
                self.ui_v_muted.set(cfg["muted"])
                self.ui_v_header.set(cfg["header_text"])
                self.ui_v_font.set(cfg["font_family"])
                self.ui_v_size.set(str(cfg["font_size"]))
                self.ui_v_w.set(str(cfg["window_w"]))
                self.ui_v_h.set(str(cfg["window_h"]))
                self.ui_v_radius.set(str(cfg["radius"]))
                self.ui_v_pad.set(str(cfg["pad"]))
                self.ui_v_gap.set(str(cfg["gap"]))
                self.ui_v_btn.set(str(cfg["btn_h"]))
                self.ui_v_field.set(str(cfg["field_h"]))
                self.ui_v_pulse.set(bool(cfg.get("pulse", False)))
                for var, title in zip(self.ui_v_titles, cfg["tab_titles"]):
                    var.set(title)
            finally:
                self._ui_filling = False

        def _ui_preview(self) -> None:
            if getattr(self, "_ui_filling", False):
                return
            # 拖数字框或连续改色会一秒触发几十次，每次都是全量重画；
            # 攒到停下 180ms 再统一跑一次，手感就不是卡了
            pending = getattr(self, "_preview_after", None)
            if pending:
                try:
                    self.after_cancel(pending)
                except tk.TclError:
                    pass
            self._preview_after = self.after(180, self._apply_preview)

        def _apply_preview(self) -> None:
            self._preview_after = None
            self.ui_cfg = self._ui_collect()
            self._apply_theme()
            self._sync_pulse()

        def _ui_save(self) -> None:
            self.ui_cfg = self._ui_collect()
            self._apply_theme()
            self._sync_pulse()
            try:
                path = save_ui_config(self.ui_cfg)
            except OSError as exc:
                messagebox.showerror(APP_TITLE, f"保存配置失败：{exc}")
                return
            self._log_to(self.log_ui, f"已保存并应用 → {path}")

        def _ui_reset(self) -> None:
            if not messagebox.askyesno(APP_TITLE, "要将界面外观恢复成默认样式吗？"):
                return
            self.ui_cfg = dict(UI_DEFAULTS)
            self._ui_fill(self.ui_cfg)
            self._apply_theme()
            self._sync_pulse()
            self._log_to(self.log_ui, "已恢复默认外观（点「保存并应用」才会写进配置文件）")

        def _ui_open_folder(self) -> None:
            folder = ui_config_path().parent
            try:
                folder.mkdir(parents=True, exist_ok=True)
                os.startfile(str(folder))       # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001
                messagebox.showinfo(APP_TITLE, f"配置文件夹：{folder}\n\n打开失败：{exc}")


    app = App()
    _gui_selftest(app)
    app.mainloop()
    return 0


def _gui_selftest(app) -> None:
    """端到端自检：STEGOBOX_GUI_SELFTEST="内容|外壳|输出" 时自动跑一次隐写。

    只给打包后的 exe 做故障取证用（真实窗口 + 真实主循环 + 真实工作线程），
    不设这个环境变量就完全不会触发。多面体用 STEGOBOX_GUI_POLYTEST="内容|外壳|输出"。
    """
    poly = os.environ.get("STEGOBOX_GUI_POLYTEST", "").strip()
    if poly:
        parts = poly.split("|")
        if len(parts) != 3:
            _trace(f"GUI 多面体自检参数不对：{poly!r}")
            return
        src, shell, out = parts
        try:
            app.notebook.select(3)
            app.v_poly_faces[0].set(shell)
            app.v_poly_faces[1].set(src)
            app.v_poly_out.set(out)
            _trace(f"GUI 多面体自检：内容={src} 外壳={shell} 输出={out}")
            app.after(300, app._do_polyglot)
        except Exception:
            _trace("GUI 多面体自检设置失败：\n" + traceback.format_exc())
        return
    spec = os.environ.get("STEGOBOX_GUI_SELFTEST", "").strip()
    if not spec:
        return
    parts = spec.split("|")
    if len(parts) != 3:
        _trace(f"GUI 自检参数不对：{spec!r}")
        return
    src, cover, out = parts
    try:
        app.notebook.select(0)
        app.v_hide_src.set(src)
        app.v_hide_cover.set(cover)
        app.v_hide_out.set(out)
        app.v_hide_pw.set(os.environ.get("STEGOBOX_GUI_SELFTEST_PW", ""))
        _trace(f"GUI 自检：内容={src} 外壳={cover} 输出={out}")
        app.after(300, app._do_hide)
    except Exception:
        _trace("GUI 自检设置失败：\n" + traceback.format_exc())


ABOUT_TEXT = """◆ 各工作模式说明 ◆

“隐写”：将一个文件隐藏于另一个文件之中，“隐藏文件”和“外壳”对于文件格式无要求。“隐藏文件”的内容会被打包放入一个 ZIP 文件中再进行隐写操作，用户无需自行压缩。该操作会在最后随机更改生成文件的哈希值，也就省去了使用“哈希修改器”的步骤。

“解除隐写”：“隐写”的逆向操作，提取隐写文件中被隐藏的文件。其功能等同于手动更改后缀并解压缩，对于应用了“旧式加密块”加密的文件是唯一解法！将文件拖入下方的日志区内，软件会自动检查文件的隐写情况“有无隐写痕迹”和哈希修改记录“是否更改过哈希值”。

“哈希修改器”：在文件末尾追加若干个随机字节，文件的 MD5 也随之改变。可用于避开针对于哈希值的查重与检测，使相同文件在检测时显示为不同的文件，拖入文件的哈希值会显示在下方的日志区。

“多面体”：生成一个多面体文件，即可以通过更改后缀的方式变化为各种格式的文件。比如一个既是 .png 图片，也是 .mp4 视频，还是 .pdf 文档的 .zip 压缩包。被放入“文件1（主身份）”的文件的格式即为生成多面体的初始格式，可以直接打开。当个人需求与以下规则不冲突时，主身份文件理论上可选择软件支持的所有文件。

  多面体处理规则：
  • 可以识别的文件格式：.png .jpg .jpeg .gif .bmp .pdf .mp3 .wav .flac .html .mhtml .mp4 .zip（.docx / .pptx / .xlsx / .jar 会被认成 zip），其它一律视为未知格式；
  • 软件会按权重（PDF > 音频 > 图片 > 网页 html > 未知格式 > 压缩包）重新排列二至五行的文件，因此生成后的提示框中可能有位置的更改，这对于文件可读性没有任何影响；
  • 当以下特殊文件单独出现时，它们必须被置于“主身份”一栏，否则将无法打开！其中只有图片格式和视频 .mp4 格式可共存，这时必须将 .mp4 格式的文件放在“主身份”一栏，图片可放在首栏外的任意一栏，这样就会生成一个既是视频也是图片的文件；
  ※ 图片格式：.png .jpeg .gif .bmp（动图文件在与 mp4 共存后会变为静态图）
  ※ 视频格式：.mp4
  ※ 网页格式：.mhtml　无法与以上两者共存
  • .zip 文件只能放在“主身份”以外的位置；
  • 同族格式（比如同时有 .mp3 .wav）在一份成品中只有位置在上的才会生效，不要往一个多面体里塞两份音频，真的不要……
  • 更改格式后的多面体文件并非能被所有软件正常识别，比如默认格式不为 .pdf 的多面体在换面后无法使用 WPS 或 Adobe Acrobat 打开。我们推荐这些软件以保证多面体的顺利打开：WinRAR / 7-Zip[.zip]、VLC[.mp3]、Firefox[.pdf]，以上软件不是唯一答案，能打开就行。
  • 未知格式的文件不管放哪一栏都不能可靠打开，比如 .txt 可能会有爆屏的乱码。这边建议把这种文件打包到 .zip 文件里再参与多面体合成。

“界面”：自定义软件内部分控件样式、颜色与行高等数值且支持保存，内置 3 种界面风格预设。

“说明”：我为什么要写这一行？
"""


# --------------------------------------------------------------------------- #
def main(argv: list | None = None) -> int:
    _start_trace()
    _ensure_streams()
    argv = list(sys.argv[1:] if argv is None else argv)
    _trace(f"main argv={argv!r}")
    try:
        return _main(argv)
    except BaseException:
        _trace("main 里未捕获的异常：\n" + traceback.format_exc())
        raise


def _main(argv: list) -> int:
    if not argv or argv[0] in {"gui", "--gui"}:
        try:
            return run_gui()
        except Exception as exc:  # noqa: BLE001
            print(f"图形界面启动失败：{exc}\n可以试试命令行：python stego_tool.py --help")
            return 1
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    return run_cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
