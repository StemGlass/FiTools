"""输出目录写不进去时的自动兜底测试（对应 Windows「受控文件夹访问」）。
模拟桌面/视频被保护：_check_writable 报错时，hide/reveal 应自动改存并给出提示。
"""
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import stego_tool as s

ROOT = Path(__file__).resolve().parent
TMP = ROOT / "_fallback_tmp"


def main() -> int:
    if TMP.exists():
        shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    ok = 0
    bad = 0

    def check(name, cond, extra=""):
        nonlocal ok, bad
        if cond:
            ok += 1
            print(f"  [ok]   {name}")
        else:
            bad += 1
            print(f"  [FAIL] {name} {extra}")

    # 假外壳 + 内容
    cover = TMP / "cover.mp4"
    cover.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x55" * (3 * 1024 * 1024))
    src = TMP / "secret.zip"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("a.txt", "hello 鲸鱼")

    out_dir = TMP / "locked"
    out_dir.mkdir()
    target = out_dir / "out.mp4"

    # 让 _check_writable 认为这个目录不可写（模拟受控文件夹访问）
    real_check = s._check_writable
    real_fallback = s._pick_writable_fallback
    fallback_dir = TMP / "fallback"
    fallback_dir.mkdir(parents=True, exist_ok=True)

    def fake_check(path):
        if Path(path) == out_dir:
            raise s.StegoError(f"写不进去：{path}（PermissionError: [Errno 13]）")
        return real_check(path)

    s._check_writable = fake_check
    s._pick_writable_fallback = lambda: fallback_dir
    try:
        info = s.hide(src, cover, target)
    finally:
        s._check_writable = real_check
        s._pick_writable_fallback = real_fallback

    check("输出被改到了备选目录", info["out"].parent == fallback_dir, f"-> {info['out']}")
    check("成品确实写出来了", info["out"].is_file(), f"-> {info['out']}")
    check("warning 里说明了原因", "受控文件夹访问" in (info["warning"] or ""), info["warning"])
    check("warning 里写了新位置", str(info["out"].parent) in (info["warning"] or ""))

    # 提取页同样兜底
    hidden = info["out"]
    rev_dir = TMP / "locked2"
    rev_dir.mkdir()

    def fake_check2(path):
        if Path(path) == rev_dir:
            raise s.StegoError("写不进去")
        return real_check(path)

    s._check_writable = fake_check2
    s._pick_writable_fallback = lambda: fallback_dir
    try:
        rinfo = s.reveal(hidden, rev_dir)
    finally:
        s._check_writable = real_check
        s._pick_writable_fallback = real_fallback
    check("提取目录被改到了备选目录", rinfo["out_dir"] == fallback_dir, f"-> {rinfo['out_dir']}")
    check("提取出的文件在", all(Path(p).is_file() for p in rinfo["files"]))
    check("提取 warning 有提示", "受控文件夹访问" in (rinfo["warning"] or ""))

    print(f"\n结果：通过 {ok} 项，失败 {bad} 项")
    if not bad:
        shutil.rmtree(TMP, ignore_errors=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
