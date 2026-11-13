# -*- coding: utf-8 -*-
"""FiTools 四种加密方式的自测。

重点验证「通用性」：把隐写成品里的加密 ZIP 切出来，用**别的程序**（标准库
zipfile、pyzipper）当普通加密压缩包去解 —— 模拟手机 / 别人电脑上装个解压
软件就能打开的场景。

7z 模式额外验证「两步都能用通用软件完成」：
成品 → 改后缀 .zip → 解出 data.7z → 用 7-Zip / WinRAR 输密码打开。
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, "_build/lib")
import py7zr  # noqa: E402
import stego_tool as st  # noqa: E402

WORK = Path("_encmodes_tmp")
PASSED = 0
FAILED = 0
PASSWORD = "FiTools口令123"
TEXT_NAME = "材料/说明.txt"


def ok(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  [通过] {name}")
    else:
        FAILED += 1
        print(f"  [失败] {name}  {detail}")


def expect_error(name: str, fn, needle: str) -> None:
    try:
        fn()
    except st.StegoError as exc:
        ok(name, needle in str(exc), f"实际提示：{exc}")
    except Exception as exc:  # noqa: BLE001
        ok(name, False, f"抛了别的异常：{type(exc).__name__}: {exc}")
    else:
        ok(name, False, "本该报错却成功了")


def make_inputs() -> tuple:
    src = WORK / "材料"
    (src / "子目录").mkdir(parents=True, exist_ok=True)
    text = "FiTools：加密方式要通用，手机也得能解开。\n" * 200
    (src / "说明.txt").write_text(text, encoding="utf-8")
    (src / "子目录" / "数据.bin").write_bytes(os.urandom(150_000))
    cover = WORK / "外壳.mp4"
    cover.write_bytes(b"\x00\x00\x00\x18ftypmp42" + os.urandom(300_000))
    return src, cover


def cut_out(path: Path, dest: Path) -> Path:
    """把隐写文件里的那一段 ZIP 切出来，当成独立的 .zip 文件。"""
    with open(path, "rb") as fp:
        span = st.locate_payload(fp, path.stat().st_size)
        fp.seek(span["start"])
        dest.write_bytes(fp.read(span["end"] - span["start"]))
    return dest


def roundtrip(src: Path, cover: Path, mode: str, label: str) -> Path:
    out = WORK / f"{label}.mp4"
    info = st.hide(src, cover, out, password=PASSWORD if mode else None, enc_mode=mode)
    got = st.reveal(out, WORK / f"{label}_out", password=PASSWORD, rename=False)
    names = sorted(p.name for p in got["files"])
    ok(f"{label} 往返内容对得上", names == ["数据.bin", "说明.txt"], str(names))
    return out


def main() -> int:
    if WORK.exists():
        shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    src, cover = make_inputs()

    print("1) 三种加密方式 + 不加密，全部能往返")
    plain = roundtrip(src, cover, "", "明文")
    std_out = roundtrip(src, cover, st.ENC_MODE_STD, "标准ZIP密码")
    aes_out = roundtrip(src, cover, st.ENC_MODE_AES, "AES256")
    legacy_out = roundtrip(src, cover, st.ENC_MODE_LEGACY, "旧式")

    print("2) 默认就是「标准 ZIP 密码」（不用选也对）")
    default_out = WORK / "默认.mp4"
    info = st.hide(src, cover, default_out, password=PASSWORD)
    ok("hide 的 enc_mode 默认是 std", info["enc_mode"] == st.ENC_MODE_STD, str(info["enc_mode"]))

    print("3) 通用性：切成 .zip 后，用标准库当普通加密压缩包打开")
    z_std = cut_out(std_out, WORK / "标准.zip")
    with zipfile.ZipFile(z_std) as zf:
        ok("标准模式：普通解压程序认得这是 ZIP",
           TEXT_NAME in zf.namelist(), str(zf.namelist()))
        ok("标准模式：条目带加密标记",
           all(i.flag_bits & 0x1 for i in zf.infolist()), "有没有加密标记")
        zf.setpassword(PASSWORD.encode("utf-8"))
        data = zf.read(TEXT_NAME)
        ok("标准模式：别的程序输对密码能解出原文",
           data.startswith("FiTools：加密方式要通用".encode("utf-8")))
        ok("标准模式：解出来的内容与源文件一致",
           data == (src / "说明.txt").read_bytes())

    print("4) 标准模式：别的程序输错密码要解不开")
    try:
        with zipfile.ZipFile(z_std) as zf:
            zf.setpassword(b"wrong-password")
            zf.read(TEXT_NAME)
    except RuntimeError:
        ok("标准模式：错密码被普通解压程序拒绝", True)
    else:
        ok("标准模式：错密码被普通解压程序拒绝", False, "竟然解开了")

    print("5) AES-256：用 pyzipper（等价于 7-Zip / 手机 App）打开")
    try:
        import pyzipper
    except ImportError:
        ok("AES 校验（跳过：本机没装 pyzipper）", True)
    else:
        z_aes = cut_out(aes_out, WORK / "aes.zip")
        with pyzipper.AESZipFile(z_aes) as zf:
            zf.setpassword(PASSWORD.encode("utf-8"))
            data = zf.read(TEXT_NAME)
            ok("AES 模式：别的程序输对密码能解出原文",
               data == (src / "说明.txt").read_bytes())
        with zipfile.ZipFile(z_aes) as zf:
            ok("AES 模式：条目压缩方式号是 99（WinZip AES 标记）",
               all(i.compress_type == 99 for i in zf.infolist()))

    print("6) 旧式加密块只有本工具能解，切片不是合法 ZIP")
    try:
        zipfile.ZipFile(cut_out(legacy_out, WORK / "旧式.zip"))
    except zipfile.BadZipFile:
        ok("旧式模式：普通解压程序确实打不开（这是它的定位）", True)
    else:
        ok("旧式模式：普通解压程序确实打不开（这是它的定位）", False, "竟然能开")

    print("7) 错密码 / 没给密码")
    for label, path in (("标准", std_out), ("AES", aes_out), ("旧式", legacy_out)):
        expect_error(f"{label}：错密码被拦下",
                     lambda p=path, l=label: st.reveal(p, WORK / f"{l}_bad", password="错的"),
                     "密码不对")
        expect_error(f"{label}：没给密码提示要密码",
                     lambda p=path, l=label: st.reveal(p, WORK / f"{l}_nopw"),
                     "密码")

    print("8) inspect 能区分三种")
    for label, path, want in (("明文", plain, ""), ("标准", std_out, st.ENC_MODE_STD),
                              ("AES", aes_out, st.ENC_MODE_AES),
                              ("旧式", legacy_out, st.ENC_MODE_LEGACY)):
        info = st.inspect(path, password=None if not want else PASSWORD)
        ok(f"inspect 报出「{label}」", info["enc_mode"] == want, str(info["enc_mode"]))

    print("9) 7z · 加密文件名：清单藏住，而且通用软件两步就能开")
    z7_out = roundtrip(src, cover, st.ENC_MODE_7Z, "7z加密文件名")
    blob7 = z7_out.read_bytes()
    for word in ("说明", "数据", "材料", "子目录"):
        ok(f"成品字节里搜不到『{word}』", word.encode("utf-8") not in blob7)

    # ① 当成普通 .zip 打开（模拟手机/别人电脑上的解压软件）
    with open(z7_out, "rb") as fp:
        span7 = st.locate_payload(fp, z7_out.stat().st_size)
    seg7 = blob7[span7["start"]:span7["end"]]
    ok("成品尾部是一个标准 ZIP", seg7[:4] == b"PK\x03\x04")
    with zipfile.ZipFile(io.BytesIO(seg7)) as zf7:
        ok("别的软件打开只看到一个 data.7z",
           zf7.namelist() == [st.SEVEN_ZIP_ENTRY], str(zf7.namelist()))
        inner7 = zf7.read(st.SEVEN_ZIP_ENTRY)
    ok("里面那层确实是 7z 数据", inner7[:6] == st.SEVEN_ZIP_SIG)

    # ② 拿 7-Zip / WinRAR 的等价物（py7zr）打开它
    try:
        with py7zr.SevenZipFile(io.BytesIO(inner7), "r"):
            no_pw_ok = True
    except Exception:  # noqa: BLE001
        no_pw_ok = False
    ok("不给密码：别的软件也列不出清单", not no_pw_ok)
    with py7zr.SevenZipFile(io.BytesIO(inner7), "r", password=PASSWORD) as z:
        names7 = z.getnames()
    ok("给密码：别的软件能列出真实文件名",
       any(TEXT_NAME.split("/")[-1] in n for n in names7), str(names7))

    # ③ 本工具这边照旧
    no_pw = st.inspect(z7_out)
    ok("inspect 认出是 7z 加密文件名", no_pw["enc_mode"] == st.ENC_MODE_7Z)
    ok("不给密码：inspect 看不到清单", no_pw["entries"] == [], str(no_pw["entries"]))
    with_pw = st.inspect(z7_out, password=PASSWORD)
    ok("给密码：inspect 能列出真实文件名",
       any(TEXT_NAME.split("/")[-1] in n for n in with_pw["entries"]),
       str(with_pw["entries"]))
    expect_error("7z：错密码被拦下",
                 lambda: st.reveal(z7_out, WORK / "z7_bad", password="错的"), "密码不对")
    expect_error("7z：没给密码提示要密码",
                 lambda: st.reveal(z7_out, WORK / "z7_nopw"), "密码")

    print("10) 旧版裸 7z 块（v1.6.0 产物）还能解")
    import struct
    legacy = WORK / "旧版成品.mp4"
    raw7 = WORK / "raw.7z"
    with py7zr.SevenZipFile(raw7, "w", password=PASSWORD, header_encryption=True) as z:
        z.writeall(src, arcname=src.name)
    size7 = raw7.stat().st_size
    with open(legacy, "wb") as dst, open(cover, "rb") as c, open(raw7, "rb") as t:
        shutil.copyfileobj(c, dst)
        dst.write(st.Z7_MAGIC)
        dst.write(struct.pack("<Q", size7))
        shutil.copyfileobj(t, dst)
        dst.write(st.ENC_END_MAGIC)
        dst.write(struct.pack("<Q", size7))
    old_got = st.reveal(legacy, WORK / "旧版解出", password=PASSWORD, rename=False)
    ok("旧格式仍能解出全部文件", len(old_got["files"]) == 2, str(old_got["files"]))
    ok("旧格式仍报 enc_mode = 7z", old_got["enc_mode"] == st.ENC_MODE_7Z)

    print("11) 加密后体积不会离谱")
    ratio = std_out.stat().st_size / cover.stat().st_size
    ok("标准模式体积比合理（<1.6x）", ratio < 1.6, f"{ratio:.2f}x")

    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
