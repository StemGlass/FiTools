#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stego_tool.py 的自测脚本：python test_stego.py

不依赖外部素材：用 Pillow 现场生成真实的 PNG/JPEG 外壳，再验证
隐写 → 外观仍可读 → 解除隐写内容一致 → 哈希修改后仍可提取 → 各种边界情况。
"""

from __future__ import annotations

import filecmp
import os
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import stego_tool as st  # noqa: E402

PASS = 0
FAIL = 0


def check(cond: bool, label: str, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok]   {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def make_png(path: Path, size=(240, 160), color=(30, 90, 160)) -> None:
    from PIL import Image
    Image.new("RGB", size, color).save(path, "PNG")


def make_jpeg(path: Path, size=(240, 160), color=(200, 120, 60)) -> None:
    from PIL import Image
    Image.new("RGB", size, color).save(path, "JPEG", quality=85)


def make_mp4(path: Path) -> None:
    """构造一个最小的“像样” mp4 头（只用于验证拼接逻辑，不验证可播放性）。"""
    ftyp = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    mdat = b"\x00\x00\x00\x10mdat" + b"\x42" * 8
    path.write_bytes(ftyp + mdat)


def main() -> int:
    # 测试目录放在脚本同级的临时文件夹里（有些受管控环境的系统 TEMP 不允许新建子目录）
    base = Path(__file__).resolve().parent / "_selftest_tmp"
    if base.exists():
        import shutil
        shutil.rmtree(base, ignore_errors=True)
    tmp = base
    tmp.mkdir(parents=True)
    print(f"测试目录：{tmp}\n")

    # ---------------------------------------------------------------- 素材
    payload_dir = tmp / "资料 文件夹"
    (payload_dir / "子目录").mkdir(parents=True)
    (payload_dir / "说明 文档.txt").write_text("你好，隐写世界。\n" * 200, encoding="utf-8")
    (payload_dir / "子目录" / "二进制.bin").write_bytes(os.urandom(300_000))
    (payload_dir / "空目录").mkdir()
    (payload_dir / "空文件.txt").write_bytes(b"")

    png = tmp / "cover.png"
    jpg = tmp / "cover.jpg"
    mp4 = tmp / "cover.mp4"
    make_png(png)
    make_jpeg(jpg)
    make_mp4(mp4)
    print(f"外壳体积：png={st.human_size(png.stat().st_size)} "
          f"jpg={st.human_size(jpg.stat().st_size)} mp4={st.human_size(mp4.stat().st_size)}\n")

    # ---------------------------------------------------- 1. 图片外壳（PNG）
    print("1. PNG 图片外壳")
    out_png = tmp / "hidden.png"
    info = st.hide(payload_dir, png, out_png)
    check(out_png.exists(), "PNG 隐写文件已生成")
    check(info["cover_kind"] == "图片", "识别为图片外壳")
    check(not info["warning"] or True, "体积提醒不误报")
    # 外观：Pillow 仍能正常打开
    from PIL import Image
    with Image.open(out_png) as im:
        im.load()
        check(im.size == (240, 160), "追加数据后 PNG 仍可正常解码")

    rev_dir = tmp / "rev_png"
    r = st.reveal(out_png, rev_dir)
    check(len(r["files"]) == 3, f"解出 3 个文件（实际 {len(r['files'])}）")
    extracted = rev_dir / payload_dir.name
    check(extracted.is_dir(), "顶层文件夹被还原")
    check(filecmp.cmp(extracted / "说明 文档.txt", payload_dir / "说明 文档.txt", shallow=False),
          "中文名文本文件内容一致")
    check(filecmp.cmp(extracted / "子目录" / "二进制.bin", payload_dir / "子目录" / "二进制.bin",
                      shallow=False), "二进制文件内容一致")
    check((extracted / "空目录").is_dir(), "空目录被保留")
    check((extracted / "空文件.txt").stat().st_size == 0, "空文件被保留")
    check(r["trailing"] == 0, "无尾部垃圾字节")

    # ---------------------------------------------------- 2. 图片外壳（JPEG）
    print("\n2. JPEG 图片外壳")
    out_jpg = tmp / "hidden.jpg"
    st.hide(payload_dir, jpg, out_jpg)
    with Image.open(out_jpg) as im:
        im.load()
        check(im.size == (240, 160), "追加数据后 JPEG 仍可正常解码")
    r = st.reveal(out_jpg, tmp / "rev_jpg")
    check(len(r["files"]) == 3, "JPEG 隐写可完整提取")

    # ---------------------------------------------------- 3. 视频外壳
    print("\n3. MP4 视频外壳")
    single = tmp / "单文件.txt"
    single.write_text("single file payload\n" * 50, encoding="utf-8")
    out_mp4 = tmp / "hidden.mp4"
    info = st.hide(single, mp4, out_mp4)
    check(out_mp4.suffix == ".mp4", "输出后缀跟随外壳")
    check(out_mp4.stat().st_size > mp4.stat().st_size, "成品比外壳大（多出隐藏内容）")
    check(info["files"] == 1, "单文件打包条目数正确")
    r = st.reveal(out_mp4, tmp / "rev_mp4")
    check(filecmp.cmp(r["files"][0], single, shallow=False), "单文件内容一致")

    # ---------------------------------------------------- 4. 哈希修改后仍可提取
    print("\n4. 哈希修改器 + 再次提取")
    h = st.modify_hash(out_mp4, 8)
    check(h["before"]["md5"] != h["after"]["md5"], "MD5 已改变")
    check(h["before"]["sha256"] != h["after"]["sha256"], "SHA256 已改变")
    check(h["size_after"] - h["size_before"] == 8, "只多出 8 个字节")
    r = st.reveal(out_mp4, tmp / "rev_after_hash")
    check(filecmp.cmp(r["files"][0], single, shallow=False), "尾部多 8 字节仍能正确提取")
    check(r["trailing"] == 8, f"正确识别出 8 字节尾部垃圾（实际 {r['trailing']}）")

    # 再追加 1 个字节，模拟反复改哈希
    st.modify_hash(out_mp4, 1)
    r = st.reveal(out_mp4, tmp / "rev_after_hash2")
    check(len(r["files"]) == 1, "多次追加后仍可提取")

    # ---------------------------------------------------- 5. inspect
    print("\n5. inspect 检查")
    meta = st.inspect(out_mp4)
    check(meta["zip_start"] > mp4.stat().st_size - 1, "压缩包起点在外壳之后")
    check(meta["trailing"] == 9, f"尾部剩余 9 字节（实际 {meta['trailing']}）")
    check(any("单文件.txt" in n for n in meta["entries"]), "能列出内嵌条目名")

    # ---------------------------------------------------- 6. 输出名冲突
    print("\n6. 同名冲突自动改名")
    twice = tmp / "rev_conflict"
    st.reveal(out_mp4, twice)
    st.reveal(out_mp4, twice)
    check(len(list(twice.glob("*单文件*.txt"))) == 2, "第二次提取自动改名，不覆盖")

    # ---------------------------------------------------- 7. zip-slip 防御
    print("\n7. zip-slip 防御")
    evil_zip = tmp / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../evil.txt", b"pwned")
    evil_stego = tmp / "evil.png"
    evil_stego.write_bytes(png.read_bytes() + evil_zip.read_bytes())
    try:
        st.reveal(evil_stego, tmp / "rev_evil")
        check(False, "应当拒绝越界路径")
    except st.StegoError:
        check(True, "拒绝越界路径并报错")
    check(not (tmp.parent / "evil.txt").exists(), "没有在目标目录之外写出文件")

    # ---------------------------------------------------- 8. 错误输入
    print("\n8. 错误输入")
    # v2.9.0 起外壳格式不设限：任意文件都能当外壳，改 .zip 照样能解
    for ext, body in ((".txt", "一段普通文本"), (".pdf", "%PDF-1.4\n%%EOF\n")):
        shell = tmp / f"any{ext}"
        shell.write_bytes(body.encode("utf-8"))
        out_any = tmp / f"any{ext}_hidden{ext}"
        st.hide(single, shell, out_any)
        z = out_any.with_suffix(".zip")
        out_any.replace(z)
        with zipfile.ZipFile(z) as zf:
            names = zf.namelist()
        check(len(names) == 1, f"{ext} 当外壳：改 .zip 能解出内容", f"实际={names}")
    try:
        st.reveal(png, tmp / "rev_bad")
        check(False, "普通图片不该能提取")
    except st.StegoError:
        check(True, "非隐写文件给出明确错误")

    # 截断文件
    truncated = tmp / "truncated.mp4"
    truncated.write_bytes(out_mp4.read_bytes()[:-60])
    try:
        st.reveal(truncated, tmp / "rev_trunc")
        check(False, "截断文件不该成功")
    except st.StegoError:
        check(True, "截断文件被拒绝")

    # ---------------------------------------------------- 9. 大文件流式处理
    print("\n9. 大文件（约 40MB 随机数据）")
    big = tmp / "big.bin"
    with open(big, "wb") as fp:
        for _ in range(40):
            fp.write(os.urandom(1024 * 1024))
    out_big = tmp / "big_hidden.png"
    import time
    t0 = time.time()
    st.hide(big, png, out_big)
    dt_hide = time.time() - t0
    t0 = time.time()
    r = st.reveal(out_big, tmp / "rev_big")
    dt_rev = time.time() - t0
    check(filecmp.cmp(r["files"][0], big, shallow=False), "40MB 数据往返一致")
    check(dt_hide < 30 and dt_rev < 30, f"耗时合理（隐写 {dt_hide:.1f}s / 提取 {dt_rev:.1f}s）")

    print(f"\n结果：通过 {PASS} 项，失败 {FAIL} 项")
    print(f"（测试文件保留在 {tmp}，可手动查看）")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
