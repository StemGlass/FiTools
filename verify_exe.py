# -*- coding: utf-8 -*-
"""打包后验证：直接驱动 dist/FiTools/FiTools.exe（windowed 版没有控制台输出，所以只看产物）。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

EXE = Path(os.environ.get("FITOOLS_EXE") or "dist/FiTools/FiTools.exe")
WORK = Path("_verify_tmp")
PASS = 0
FAIL = 0


def ok(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok]   {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def run(*args: str, timeout: int = 120) -> int:
    p = subprocess.run([str(EXE), *args], capture_output=True, timeout=timeout)
    return p.returncode


def main() -> int:
    if WORK.exists():
        shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    src = WORK / "材料"
    src.mkdir()
    (src / "说明.txt").write_text("FiTools 1.5.0 通用加密\n" * 100, encoding="utf-8")
    cover = WORK / "外壳.mp4"
    cover.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 1200)

    print("1) 三种模式各跑一遍 exe 的 hide + reveal")
    for label, extra in (("std", []), ("aes", ["-E", "aes"]), ("legacy", ["-E", "legacy"])):
        out = WORK / f"成品_{label}.mp4"
        rc = run("hide", "-i", str(src), "-c", str(cover), "-o", str(out),
                 "-p", "验证口令", *extra)
        ok(f"{label} hide 退出码 0", rc == 0, f"rc={rc}")
        ok(f"{label} 产出文件存在", out.exists() and out.stat().st_size > cover.stat().st_size)
        dest = WORK / f"提取_{label}"
        rc = run("reveal", "-i", str(out), "-o", str(dest), "-p", "验证口令")
        got = list(dest.rglob("说明.txt")) if dest.exists() else []
        ok(f"{label} reveal 提取成功", rc == 0 and got, f"rc={rc}")
        if got:
            ok(f"{label} 内容一致", got[0].read_text(encoding="utf-8").startswith("FiTools 1.5.0"))

    print("2) 核心承诺：标准模式的成品切成 .zip 后，别的程序能开")
    with open(WORK / "成品_std.mp4", "rb") as fp:
        data = fp.read()
    idx = data.rfind(b"PK\x05\x06")
    eocd = data[idx:idx + 22]
    cd_size = int.from_bytes(eocd[12:16], "little")
    cd_off = int.from_bytes(eocd[16:20], "little")
    start = idx - cd_size - cd_off
    zpath = WORK / "单独切出来.zip"
    zpath.write_bytes(data[start:])
    with zipfile.ZipFile(zpath) as zf:
        ok("普通 zipfile 能打开切出来的包", "材料/说明.txt" in zf.namelist())
        zf.setpassword("验证口令".encode("utf-8"))
        ok("输对密码能读出内容", zf.read("材料/说明.txt").startswith("FiTools 1.5.0".encode()))

    print("3) AES 模式的包确实是 AES（压缩方式号 99）")
    with open(WORK / "成品_aes.mp4", "rb") as fp:
        data = fp.read()
    idx = data.rfind(b"PK\x05\x06")
    eocd = data[idx:idx + 22]
    start = idx - int.from_bytes(eocd[12:16], "little") - int.from_bytes(eocd[16:20], "little")
    (WORK / "aes.zip").write_bytes(data[start:])
    with zipfile.ZipFile(WORK / "aes.zip") as zf:
        ok("AES 包条目全是 99 号方法", all(i.compress_type == 99 for i in zf.infolist()))

    print("4) GUI 能起来（启动后仍存活 = 没崩溃）")
    p = subprocess.Popen([str(EXE)])
    time.sleep(8)
    ok("GUI 进程存活", p.poll() is None, f"退出码 {p.poll()}")
    p.terminate()
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        p.kill()

    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
