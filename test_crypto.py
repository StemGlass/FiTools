# -*- coding: utf-8 -*-
"""FiTools 口令加密功能的自测（需要 Pillow 生成真实图片外壳）。

本套件专门验证**旧式加密块（legacy / SBXCRYPT）**这一路；
新式的「标准 ZIP 密码」和「AES-256」在 test_enc_modes.py 里测。
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

import stego_tool as S
from PIL import Image

TMP = Path("_crypto_tmp")
PASSED = 0
FAILED = 0
LEGACY = {"enc_mode": S.ENC_MODE_LEGACY}   # 默认已经是 std 了，这里要显式指定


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
    except S.StegoError as exc:
        ok(name, needle in str(exc), f"实际提示：{exc}")
    except Exception as exc:  # noqa: BLE001
        ok(name, False, f"抛了别的异常：{type(exc).__name__}: {exc}")
    else:
        ok(name, False, "本该报错却成功了")


def make_cover(path: Path, size=(320, 240), color=(30, 90, 160)) -> Path:
    img = Image.new("RGB", size, color)
    img.putpixel((10, 10), (255, 0, 0))
    img.save(path)
    return path


def make_src(root: Path) -> Path:
    d = root / "资料"
    d.mkdir(parents=True, exist_ok=True)
    (d / "中文笔记.txt").write_text("鲸鱼女仆的秘密笔记\n第二行\n", encoding="utf-8")
    (d / "empty.bin").write_bytes(b"")
    (d / "空目录").mkdir(exist_ok=True)
    (d / "sub" / "deep.log").parent.mkdir(parents=True, exist_ok=True)
    (d / "sub" / "deep.log").write_bytes(bytes(range(256)) * 40)
    return d


def read_zip_span_names(zf_path: Path) -> list:
    import zipfile
    with zipfile.ZipFile(zf_path) as zf:
        return zf.namelist()


def main() -> int:
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir()
    try:
        src = make_src(TMP)
        cover_png = make_cover(TMP / "cover.png")
        cover_jpg = make_cover(TMP / "cover.jpg", color=(10, 40, 90))

        print("1) 加密隐写 + 正确密码提取")
        out = TMP / "enc_out.png"
        info = S.hide(src, cover_png, out, password="鲸鱼123!@#", **LEGACY)
        ok("返回 encrypted=True", info["encrypted"] is True)
        ok("成品存下来且比外壳大", out.exists() and out.stat().st_size > cover_png.stat().st_size)
        blob = out.read_bytes()
        ok("外壳字节原样保留", blob[:cover_png.stat().st_size] == cover_png.read_bytes())
        ok("隐藏区以 SBXCRYPT 开头", S.ENC_MAGIC in blob)
        ok("尾部有 SBXENDMARK", blob.rstrip()[-40:].find(S.ENC_END_MAGIC) != -1 or S.ENC_END_MAGIC in blob[-200:])
        ok("图片外壳仍可解码", _can_open(out))

        dest = TMP / "extract1"
        rv = S.reveal(out, dest, password="鲸鱼123!@#")
        ok("提取出 3 个文件条目", len(rv["files"]) == 3, str([p.name for p in rv["files"]]))
        ok("加密标记正确", rv["encrypted"] is True)
        got = (dest / "资料" / "中文笔记.txt").read_text(encoding="utf-8")
        ok("中文内容一致", got.startswith("鲸鱼女仆的秘密笔记"))
        ok("深层文件一致", (dest / "资料" / "sub" / "deep.log").read_bytes() == bytes(range(256)) * 40)
        ok("空文件/空目录保留", (dest / "资料" / "empty.bin").exists() and (dest / "资料" / "空目录").is_dir())

        print("2) 密码错误 / 没给密码")
        expect_error("错误密码明确报错", lambda: S.reveal(out, TMP / "x1", password="wrong"), "密码不对")
        expect_error("不给密码提示要密码", lambda: S.reveal(out, TMP / "x2"), "加密")

        print("3) 随机性：同一内容加密两次密文不同")
        out_b = TMP / "enc_out_b.png"
        S.hide(src, cover_png, out_b, password="鲸鱼123!@#", **LEGACY)
        a = S.file_digests(out)
        b = S.file_digests(out_b)
        ok("两次 MD5 不同", a["md5"] != b["md5"])
        ok("两次 SHA256 不同", a["sha256"] != b["sha256"])

        print("4) inspect（有/无密码）")
        i1 = S.inspect(out)
        ok("inspect 认出加密块", i1["encrypted"] is True and i1["entries"] == [])
        ok("inspect 报出明文长度 > 0", i1["plain_size"] > 0)
        i2 = S.inspect(out, password="鲸鱼123!@#")
        ok("给密码后能列出 6 个条目", len(i2["entries"]) == 6, str(i2["entries"][:3]))

        print("5) 加密 + 哈希修改器 仍可提取")
        mod = TMP / "enc_mod.png"
        shutil.copy2(out, mod)
        h = S.modify_hash(mod, 7)
        ok("哈希确实变了", h["before"]["sha256"] != h["after"]["sha256"])
        rv2 = S.reveal(mod, TMP / "extract2", password="鲸鱼123!@#")
        ok("改哈希后照样提取", len(rv2["files"]) == 3)
        ok("报告尾部多出 7 字节", rv2["trailing"] == 7, str(rv2["trailing"]))

        print("6) 篡改密文 1 字节必须被发现")
        bad = TMP / "enc_bad.png"
        data = bytearray(out.read_bytes())
        span = _locate(out)
        target = span["start"] + S.ENC_HEADER_LEN + 5
        data[target] ^= 0xFF
        bad.write_bytes(bytes(data))
        expect_error("密文被改后报校验失败", lambda: S.reveal(bad, TMP / "x3", password="鲸鱼123!@#"), "校验失败")

        print("7) JPEG 外壳 + 加密")
        out_jpg = TMP / "enc_out.jpg"
        S.hide(src, cover_jpg, out_jpg, password="p@ss word 中文", **LEGACY)
        ok("jpg 外壳仍可解码", _can_open(out_jpg))
        rv3 = S.reveal(out_jpg, TMP / "extract3", password="p@ss word 中文")
        ok("jpg 外壳内容一致", len(rv3["files"]) == 3)

        print("8) 不加密的老路径没被破坏")
        plain = TMP / "plain.png"
        pi = S.hide(src, cover_png, plain)
        ok("encrypted=False", pi["encrypted"] is False)
        ok("明文 ZIP 仍可用 zipfile 直接读", len(read_zip_span_names(plain)) == 6)
        rv4 = S.reveal(plain, TMP / "extract4")
        ok("明文提取正常", len(rv4["files"]) == 3 and rv4["encrypted"] is False)

        print("9) 大文件性能（20MB）")
        big = TMP / "big.bin"
        big.write_bytes(bytes(range(256)) * (20 * 1024 * 1024 // 256))
        out_big = TMP / "big_enc.mp4"
        cover_mp4 = _fake_mp4(TMP / "cover.mp4")
        t0 = time.time()
        S.hide(big, cover_mp4, out_big, password="speedtest", **LEGACY)
        enc_s = time.time() - t0
        t0 = time.time()
        rv5 = S.reveal(out_big, TMP / "extract5", password="speedtest")
        dec_s = time.time() - t0
        ok("20MB 加密往返一致",
           Path(rv5["files"][0]).read_bytes() == big.read_bytes())
        print(f"      隐写 {enc_s:.2f}s / 提取 {dec_s:.2f}s")
        ok("加密速度可接受（<20s）", enc_s < 20, f"{enc_s:.2f}s")

        print("10) 边界：空文件内容 / 单字节密码")
        solo = TMP / "solo.txt"
        solo.write_text("hi", encoding="utf-8")
        out_solo = TMP / "solo_out.png"
        S.hide(solo, cover_png, out_solo, password="1", **LEGACY)
        ok("单字节密码可用", len(S.reveal(out_solo, TMP / "extract6", password="1")["files"]) == 1)
    finally:
        pass

    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


def _can_open(path: Path) -> bool:
    try:
        with Image.open(path) as img:
            img.load()
        return True
    except Exception:  # noqa: BLE001
        return False


def _fake_mp4(path: Path) -> Path:
    """造一个最小的 ftyp 头冒充 MP4（本工具只按后缀判断外壳类型）。"""
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
                     + bytes(4096))
    return path


def _locate(path: Path) -> dict:
    size = path.stat().st_size
    with open(path, "rb") as fp:
        return S.locate_payload(fp, size)


if __name__ == "__main__":
    raise SystemExit(main())
