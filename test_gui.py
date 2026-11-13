#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GUI 冒烟测试：自动点一遍「隐写 → 解除隐写 → 改哈希」的按钮流程。

做法：把 Tk.mainloop 换成自己泵消息的假循环，把弹窗换成静默函数，
窗口一开始就 withdraw，所以不会真的弹出来打扰人。
需要 Pillow 造一张真 PNG 当外壳。
"""

from __future__ import annotations

import shutil
import sys
import time
import tkinter
import zipfile
from pathlib import Path
from tkinter import messagebox

sys.path.insert(0, str(Path(__file__).parent))
LIB = Path(__file__).resolve().parent / "_build" / "lib"   # 打包时用的第三方库（tkinterdnd2）
if LIB.exists():
    sys.path.insert(0, str(LIB))
import stego_tool as st  # noqa: E402

BASE = Path(__file__).resolve().parent / "_gui_test_tmp"
PASS = FAIL = 0


def check(cond: bool, label: str, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok]   {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")



def settle(win, ms=260):
    """等防抖的界面预览真正执行完：这段时间里 Tk 的 after 回调才会跑。"""
    import time as _t
    end = _t.perf_counter() + ms / 1000.0
    while _t.perf_counter() < end:
        win.update()
        _t.sleep(0.005)


class FakeDropEvent:
    """冒充 tkdnd 发来的 <<Drop>> 事件（data 是 Tcl 列表）。"""

    def __init__(self, files: list) -> None:
        self.data = " ".join("{" + f + "}" for f in files)
        self.action = "copy"
        self.type = "DND_Files"


def main() -> int:
    from PIL import Image

    if BASE.exists():
        shutil.rmtree(BASE, ignore_errors=True)
    BASE.mkdir(parents=True)
    cover = BASE / "封面.png"
    Image.new("RGB", (320, 200), (25, 80, 150)).save(cover, "PNG")
    payload = BASE / "要藏的内容.txt"
    payload.write_text("GUI 冒烟测试\n" * 100, encoding="utf-8")
    stego_out = BASE / "成品.png"
    revealed_dir = BASE / "提取结果"

    messagebox.showinfo = lambda *a, **k: None
    messagebox.showwarning = lambda *a, **k: None
    messagebox.showerror = lambda *a, **k: None

    def fake_mainloop(self, n: int = 0):
        def pump(seconds: float = 90.0) -> None:
            deadline = time.time() + seconds
            while self.busy and time.time() < deadline:
                self.update()
                time.sleep(0.02)
            self.update()

        self.withdraw()
        self.update()
        check(len(self.notebook.tabs()) == 6, "六个页签都建好了")

        # --- 页签 1：隐写
        self.notebook.select(0)
        self.v_hide_src.set(str(payload))
        self.v_hide_cover.set(str(cover))
        self.v_hide_out.set(str(stego_out))
        self._do_hide()
        pump()
        check(stego_out.exists() and stego_out.stat().st_size > cover.stat().st_size,
              "隐写按钮产出了成品")

        # --- 页签 2：解除隐写
        self.notebook.select(1)
        self.v_rev_src.set(str(stego_out))
        self.v_rev_out.set(str(revealed_dir))
        self._do_reveal()
        pump()
        got = list(revealed_dir.rglob("要藏的内容.txt"))
        check(bool(got), "提取按钮还原出文件", self.log_reveal.get("1.0", "end").strip())
        check(got and got[0].read_bytes() == payload.read_bytes(), "提取内容与原文一致")

        # --- 页签 3：哈希修改器
        self.notebook.select(2)
        before = stego_out.stat().st_size
        self.v_hash_file.set(str(stego_out))
        self.v_hash_n.set("4")
        self._do_hash()
        pump()
        check(stego_out.stat().st_size == before + 4, "哈希修改器追加了 4 字节")

        # 改完哈希后还能解出来（GUI 流程也验证一遍）
        self.notebook.select(1)
        self.v_rev_out.set(str(BASE / "二次提取"))
        self._do_reveal()
        pump()
        check(any((BASE / "二次提取").rglob("要藏的内容.txt")), "改哈希后仍能提取")

        # --- 页签 4：多面体（图片 + PDF 说明书 + 压缩包，三个面自己拼）
        my_pdf = BASE / "我的说明页.pdf"
        parts = [b"%PDF-1.4\n"]
        offs = []
        for obj in (b"1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n",
                    b"2 0 obj\n<</Type/Pages/Kids[3 0 R]/Count 1>>\nendobj\n",
                    b"3 0 obj\n<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>\nendobj\n"):
            offs.append(sum(len(x) for x in parts))
            parts.append(obj)
        xref_pos = sum(len(x) for x in parts)
        parts.append(b"xref\n0 4\n0000000000 65535 f \n"
                     + b"".join(b"%010d 00000 n \n" % o for o in offs))
        parts.append(b"trailer\n<</Size 4/Root 1 0 R>>\nstartxref\n"
                     + str(xref_pos).encode() + b"\n%%EOF\n")
        my_pdf.write_bytes(b"".join(parts))

        poly_zip = BASE / "内容.zip"
        with zipfile.ZipFile(poly_zip, "w") as zf:
            zf.write(payload, "要藏的内容.txt")

        self.notebook.select(3)
        poly_out = BASE / f"多面体{cover.suffix}"
        self.v_poly_faces[0].set(str(cover))
        self.v_poly_faces[1].set(str(my_pdf))
        self.v_poly_faces[2].set(str(poly_zip))
        self.v_poly_out.set(str(poly_out))
        self._do_polyglot()
        pump()
        check(poly_out.exists() and poly_out.stat().st_size > cover.stat().st_size,
              "多面体按钮产出了成品", self.log_poly.get("1.0", "end").strip())
        head8 = poly_out.read_bytes()[:8]
        check(head8.startswith(b"\x89PNG") or head8.startswith(b"\xff\xd8"),
              "多面体主身份还是图片")
        poly_bytes = poly_out.read_bytes()
        check(b"%PDF-" in poly_bytes, "PDF 那个面在成品里")
        check(b"1 0 obj" in poly_bytes, "自己那份 PDF 的对象也拼进去了")
        check(b"<html" not in poly_bytes, "没放网页就没有网页面")
        with zipfile.ZipFile(poly_out) as zf:      # 改后缀就是压缩包
            poly_names = zf.namelist()
        check(any(n.endswith("要藏的内容.txt") for n in poly_names),
              "多面体当压缩包能读出内容")

        # --- 多面体：再加一个 MP3 面
        mp3_path = BASE / "配乐.mp3"
        frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + b"\x00" * (417 - 4)
        mp3_path.write_bytes(frame * 40)
        mp3_out = BASE / f"带MP3{cover.suffix}"
        self.v_poly_faces[3].set(str(mp3_path))
        self.v_poly_out.set(str(mp3_out))
        self._do_polyglot()
        pump()
        check(mp3_out.exists(), "加 MP3 面也产出了成品",
              self.log_poly.get("1.0", "end").strip())
        check(frame * 40 in mp3_out.read_bytes(), "成品里确实有那段 MP3 数据")
        with zipfile.ZipFile(mp3_out) as zf:
            check(any(n.endswith("要藏的内容.txt") for n in zf.namelist()),
                  "带 MP3 的成品改后缀仍能解出内容")
        self.v_poly_faces[3].set("")

        # --- 口令加密：隐写 → 正确密码提取
        enc_out = BASE / "加密成品.png"
        enc_dir = BASE / "加密提取"
        self.notebook.select(0)
        self.v_hide_src.set(str(payload))
        self.v_hide_cover.set(str(cover))
        self.v_hide_out.set(str(enc_out))
        self.v_hide_pw.set("gui密码123")
        self._do_hide()
        pump()
        check(enc_out.exists() and enc_out.stat().st_size > cover.stat().st_size,
              "加密隐写产出了成品", self.log_hide.get("1.0", "end").strip())
        check(not (st.ENC_MAGIC in enc_out.read_bytes()),
              "默认用标准 ZIP 密码（不是旧式加密块）")
        probe = st.inspect(str(enc_out))
        check(probe["encrypted"] and probe["enc_mode"] == st.ENC_MODE_STD,
              "成品里的加密区段被识别为标准 ZIP 密码")
        check("输入密码" in self.log_hide.get("1.0", "end"), "完成提示里说明了通用解法")

        # --- 7z 模式：下拉切换后成品不泄漏文件名
        enc7 = BASE / "7z成品.png"
        self.notebook.select(0)
        self.v_hide_out.set(str(enc7))
        self.v_hide_pw.set("gui密码123")
        self.v_hide_mode.set(st.ENC_MODE_LABELS[st.ENC_MODE_7Z])
        self._do_hide()
        pump()
        check(enc7.exists(), "7z 模式产出了成品",
              self.log_hide.get("1.0", "end").strip())
        blob7 = enc7.read_bytes()
        check(b"\xe8\xa6\x81\xe8\x97\x8f" not in blob7,  # “要藏”
              "7z 成品里看不到内容文件名")
        check(st.inspect(str(enc7))["enc_mode"] == st.ENC_MODE_7Z,
              "成品被识别为 7z 加密文件名")
        self.v_hide_mode.set(st.ENC_MODE_LABELS[st.ENC_MODE_STD])

        self.notebook.select(1)
        self.v_rev_src.set(str(enc_out))
        self.v_rev_pw.set("gui密码123")
        self.v_rev_out.set(str(enc_dir))
        self._do_reveal()
        pump()
        got2 = list(enc_dir.rglob("要藏的内容.txt"))
        check(got2 and got2[0].read_bytes() == payload.read_bytes(), "正确密码提取成功")

        # --- 口令加密：错误密码 / 没填密码
        self.log_reveal.delete("1.0", "end")
        self.v_rev_pw.set("错的密码")
        self.v_rev_out.set(str(BASE / "错密码提取"))
        self._do_reveal()
        pump()
        check("密码不对" in self.log_reveal.get("1.0", "end"), "错误密码被拦下并提示")

        self.log_reveal.delete("1.0", "end")
        self.v_rev_pw.set("")
        self.v_rev_out.set(str(BASE / "无密码提取"))
        self._do_reveal()
        pump()
        check("加密" in self.log_reveal.get("1.0", "end"), "没填密码时提示需要密码")

        # --- 页签 6：界面编辑器（配色/字体/名字，改完即时生效）
        cfg_path = BASE / "界面配置" / "ui.json"
        orig_cfg_path = st.ui_config_path
        st.ui_config_path = lambda: cfg_path          # 别动用户真正的 %APPDATA% 配置
        try:
            self.notebook.select(5)
            check(len(self.ui_v_titles) == len(st.UI_DEFAULTS["tab_titles"]),
                  "界面编辑器：每个页签都有改名输入框")

            self._ui_preset(st.UI_PRESETS["CMD"])
            settle(self)
            self.update()
            check(st._is_dark(self.ui_cfg["bg"]), "选「CMD」后背景真的变深了")
            check(self.header.pal["accent"] == self.ui_cfg["accent"],
                  "顶部横幅跟着换成新主色",
                  f"header={self.header.pal['accent']}")

            self.ui_v_accent.set("这不是颜色")
            self.ui_v_titles[0].set("① 藏起来")
            self._ui_preview()
            settle(self)
            self.update()
            check(self._ui_collect()["accent"] == st.UI_PRESETS["CMD"]["accent"],
                  "乱填的颜色被退回上一个合法值")
            check(self.notebook.tab(0, "text") == "① 藏起来", "改页签名立刻生效",
                  f"实际={self.notebook.tab(0, 'text')!r}")

            self._ui_save()
            self.update()
            check(cfg_path.exists(), "配置写进了配置文件")
            reloaded = st.load_ui_config()
            check(reloaded["tab_titles"][0] == "① 藏起来"
                  and reloaded["bg"] == st.UI_PRESETS["CMD"]["bg"],
                  "重新读回来的内容和刚才一致")

            self.ui_cfg = dict(st.UI_DEFAULTS)
            self._ui_fill(self.ui_cfg)
            self._apply_theme()
            self.update()
            check(self.notebook.tab(0, "text") == "① 隐写", "恢复默认把页签名也还原了")
        finally:
            st.ui_config_path = orig_cfg_path

        # --- 拖拽：直接喂一个假的 <<Drop>> 事件给处理函数
        check(self._dnd_type is not None, "拖拽目标注册成功（tkinterdnd2 可用）")
        if self._dnd_type is not None:
            self.notebook.select(0)
            for var in (self.v_hide_src, self.v_hide_cover, self.v_hide_out):
                var.set("")
            self._on_drop_event(FakeDropEvent([str(payload), str(cover)]))
            self.update()
            check(self.v_hide_src.get() == str(payload), "隐写页拖拽：普通文件落到「内容」",
                  f"实际={self.v_hide_src.get()!r}")
            check(self.v_hide_cover.get() == str(cover), "隐写页拖拽：图片落到「外壳」",
                  f"实际={self.v_hide_cover.get()!r}")
            check(bool(self.v_hide_out.get()), "隐写页拖拽：自动算出输出路径")

            self.notebook.select(1)
            self.v_rev_pw.set("上一次的残留密码")
            self._on_drop_event(FakeDropEvent([str(stego_out)]))
            self.update()
            check(self.v_rev_src.get() == str(stego_out), "解除页拖拽：填入隐写文件",
                  f"实际={self.v_rev_src.get()!r}")
            check(self.v_rev_pw.get() == "", "解除页拖拽：顺手清空旧密码")

            self.notebook.select(2)
            self.v_hash_file.set("")
            self.log_hash.delete("1.0", "end")
            self._on_drop_event(FakeDropEvent([str(stego_out)]))
            self.update()
            check(self.v_hash_file.get() == str(stego_out), "哈希页拖拽：填入文件",
                  f"实际={self.v_hash_file.get()!r}")
            check("MD5" in self.log_hash.get("1.0", "end"), "哈希页拖拽：顺手列出当前哈希")

            # --- 拖到具体输入框上：只填这一栏，不做猜测
            self.notebook.select(0)
            for var in (self.v_hide_src, self.v_hide_cover, self.v_hide_out):
                var.set("")
            self._fill_src(str(cover))          # 图片拖到「要藏的内容」框
            self.update()
            check(self.v_hide_src.get() == str(cover), "拖到「内容」框：图片也当内容收下",
                  f"实际={self.v_hide_src.get()!r}")
            check(self.v_hide_cover.get() == "", "拖到「内容」框：不会顺手误填外壳",
                  f"实际={self.v_hide_cover.get()!r}")

            self.v_hide_cover.set("")
            self._fill_cover(str(payload))      # 非媒体拖到「外壳」框
            self.update()
            check(self.v_hide_cover.get() == str(payload),
                  "拖到「外壳」框：非媒体文件也能当外壳（v2.9.0 起放开）",
                  f"实际={self.v_hide_cover.get()!r}")

            # 外壳已就位时，往空白处拖一个图片 -> 该当内容，而不是把外壳换掉
            self.v_hide_src.set("")
            self.v_hide_cover.set(str(cover))
            self.v_hide_out.set("")
            self._on_drop_event(FakeDropEvent([str(cover)]))
            self.update()
            check(self.v_hide_src.get() == str(cover), "外壳已填时拖图片：自动当内容",
                  f"实际={self.v_hide_src.get()!r}")
            check(self.v_hide_cover.get() == str(cover), "外壳已填时拖图片：外壳没被顶掉",
                  f"实际={self.v_hide_cover.get()!r}")

        self.destroy()

    tkinter.Tk.mainloop = fake_mainloop
    try:
        st.run_gui()
    except Exception as exc:  # noqa: BLE001
        print(f"  [FAIL] GUI 运行抛出异常：{type(exc).__name__}: {exc}")
        return 1

    print(f"\n结果：通过 {PASS} 项，失败 {FAIL} 项")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

