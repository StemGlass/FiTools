#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键把 stego_tool.py 打包成 dist\\FiTools\\FiTools.exe（文件夹版）。

    python build_exe.py              # 默认：文件夹版，启动快、不依赖系统临时目录
    python build_exe.py --onefile    # 单文件版：只有一个 exe，但启动要解压到 %TEMP%

做四件事：
  1. 确保 _build\\lib 里有 PyInstaller（先试 pip，装不上就下载 wheel 直接解包）；
  2. 准备 fitools.ico（没有就用 Pillow 画一个；已存在则复用），它既当 exe 图标，
     也会用 --add-data 一起打包，好让窗口启动时自己 iconbitmap 设任务栏图标；
  3. 调 PyInstaller 构建，并把 tkinterdnd2（拖拽用的 tkdnd）以及 pyzipper /
     pycryptodomex（AES-256 加密 ZIP）一起带上；
  4. 把产物的强制完整性标签改回 Medium（见 fix_integrity 的注释，这是踩过大坑的）。

过程中把 tempfile.mkdtemp 换成普通 makedirs：某些受限环境（含 DSH 沙箱）里
mkdtemp 用的 0o700 目录不继承 ACL，会导致里面建不了文件。

旧产物目录被占用/锁住时，可以换个输出目录打（之后自己把文件夹挪回去）：
    set FITOOLS_DIST=dist_v18 && python build_exe.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "_build"
LIB = BUILD / "lib"
DIST = Path(os.environ.get("FITOOLS_DIST") or (ROOT / "dist"))
PY = sys.executable

APP = os.environ.get("FITOOLS_APP") or "FiTools"


def patch_mkdtemp() -> None:
    """让 mkdtemp 用普通 makedirs（不设 0o700），避免 ACL 不继承导致 PermissionError。"""
    real_gettempdir = tempfile.gettempdir

    def mkdtemp(suffix=None, prefix=None, dir=None):  # type: ignore[no-untyped-def]
        base = dir or real_gettempdir()
        for _ in range(200):
            name = next(tempfile._get_candidate_names())  # noqa: SLF001
            path = os.path.join(base, (prefix or "") + name + (suffix or ""))
            try:
                os.makedirs(path)
            except FileExistsError:
                continue
            return path
        raise FileExistsError("mkdtemp 找不到可用名字")

    tempfile.mkdtemp = mkdtemp  # type: ignore[assignment]


def ensure_pyinstaller() -> bool:
    if (LIB / "PyInstaller").is_dir():
        print(f"使用已有的 PyInstaller：{LIB / 'PyInstaller'}")
        return True
    LIB.mkdir(parents=True, exist_ok=True)
    print("本地没有 PyInstaller，先试着用 pip 装到 _build\\lib …")
    env = dict(os.environ, TMP=str(BUILD / "tmp"), TEMP=str(BUILD / "tmp"))
    (BUILD / "tmp").mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [PY, "-m", "pip", "install", "--target", str(LIB), "--no-cache-dir",
         "--disable-pip-version-check", "--timeout", "120", "pyinstaller"],
        cwd=str(ROOT), env=env, check=False,
    )
    if (LIB / "PyInstaller").is_dir():
        return True

    print("pip 没装上（受限网络/沙箱常见），改成直接下载 wheel 解包 …")
    subprocess.run([PY, str(BUILD / "fetch_deps.py")], cwd=str(ROOT), check=False)
    return (LIB / "PyInstaller").is_dir()


def make_icon() -> Path | None:
    """准备一个蓝底白色小鱼的 ico；没有 Pillow 就返回 None。

    图标同时要干两件事：给 PyInstaller 当 exe 图标，以及随程序分发、
    让窗口自己 `iconbitmap` 设任务栏图标（否则任务栏是 Tk 的羽毛笔）。
    所以文件落在项目根目录、并会被 --add-data 打进去。
    """
    keep = ROOT / "fitools.ico"
    if keep.is_file():
        return keep
    try:
        from PIL import Image, ImageDraw
    except Exception:  # noqa: BLE001
        return None

    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, size - 6, size - 6), fill=(31, 95, 168, 255))
    d.ellipse((24, 24, size - 24, size - 24), outline=(255, 255, 255, 60), width=4)
    white = (255, 255, 255, 255)
    # 鱼身（椭圆）—— 左边留出尾巴的位置
    d.ellipse((52, 88, 196, 172), fill=white)
    # 尾鳍
    d.polygon([(58, 130), (18, 92), (18, 168)], fill=white)
    # 背鳍和腹鳍
    d.polygon([(112, 90), (140, 90), (126, 66)], fill=white)
    d.polygon([(112, 170), (140, 170), (126, 194)], fill=white)
    # 眼睛
    d.ellipse((160, 116, 174, 130), fill=(31, 95, 168, 255))
    # 一点水泡
    d.ellipse((206, 76, 220, 90), fill=white)
    d.ellipse((226, 100, 234, 108), fill=white)

    path = keep
    img.save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64),
                          (128, 128), (256, 256)])
    return path


def fix_integrity(target: Path) -> bool:
    """把产物（及其子项）的强制完整性标签改回普通 Medium。

    DSH 沙箱之类受限环境里新建的文件会带上 `Low Mandatory Level` 标签，
    而 Windows 启动 exe 时会照这个标签把进程降成低完整性：表面看着一切正常，
    实际上桌面/文档/视频/临时目录统统写不进去。这个坑真实踩过 ——
    用户双击出来的程序一直报“输出目录写不进去”，查了半天才发现是标签问题。
    """
    if os.name != "nt" or not target.exists():
        return False
    try:
        subprocess.run(
            ["icacls", str(target), "/setintegritylevel", "(OI)(CI)M", "/T", "/C", "/Q"],
            capture_output=True, check=False,
        )
        if target.is_file():
            subprocess.run(["icacls", str(target), "/setintegritylevel", "M"],
                           capture_output=True, check=False)
        return True
    except Exception:  # noqa: BLE001
        return False


def main() -> int:
    if not ensure_pyinstaller():
        print("打包失败：拿不到 PyInstaller。\n"
              "可以联网时手动执行：python -m pip install pyinstaller")
        return 1

    patch_mkdtemp()
    sys.path.insert(0, str(LIB))
    os.environ["PYTHONPATH"] = str(LIB) + os.pathsep + os.environ.get("PYTHONPATH", "")

    work = BUILD / "work"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)

    icon = make_icon()
    print("图标：", icon.name if icon else "（没有 Pillow，跳过）")

    onefile = "--onefile" in sys.argv[1:]     # 默认打文件夹版：启动快、不吃 %TEMP%
    onedir = not onefile
    args = [
        "--noconfirm", "--clean",
        "--onedir" if onedir else "--onefile", "--windowed",
        "--name", APP,
        "--distpath", str(DIST),
        "--workpath", str(work),
        "--specpath", str(BUILD),
        "--collect-all", "tkinterdnd2",       # 拖拽用的 tkdnd 二进制要跟着走
    # Pillow 只用 Image / ImageDraw / ImageOps 那一小块，
    # numpy 是它的可选加速后端，打进去要白占 27MB
    "--exclude-module", "numpy",
    "--exclude-module", "scipy",
    "--exclude-module", "matplotlib",
    "--exclude-module", "PIL.ImageQt",
        "--collect-all", "pyzipper",          # AES-256 加密 ZIP 用
        "--collect-all", "Cryptodome",        # pyzipper 的加密后端
        "--collect-all", "py7zr",             # 7z · 加密文件名用
        "--collect-all", "pyzstd",            # 7z 的解码后端们（都是 C 扩展）
        "--collect-all", "pyppmd",
        "--collect-all", "pybcj",
        "--collect-all", "inflate64",
        "--collect-all", "multivolumefile",
        "--collect-all", "texttable",
        "--hidden-import", "py7zr.callbacks",
    ]
    icons_dir = ROOT / "_build" / "icons"
    if icons_dir.is_dir():
        args += ["--add-data", f"{icons_dir}{os.pathsep}icons"]
    if icon:
        args += ["--icon", str(icon)]
        # 图标还得跟着程序走，不然窗口自己没法设任务栏图标
        args += ["--add-data", f"{icon}{os.pathsep}."]
    args.append(str(ROOT / (os.environ.get("FITOOLS_SRC") or "stego_tool.py")))

    print("开始打包 …", "（文件夹版）" if onedir else "（单文件版）")
    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print("导入 PyInstaller 失败：", LIB)
        return 1
    pyi.run(args)

    exe = (DIST / APP / f"{APP}.exe") if onedir else (DIST / f"{APP}.exe")
    if exe.exists():
        fixed = fix_integrity(DIST / APP if onedir else exe)
        print("完整性标签：", "已恢复为普通(Medium)" if fixed else "（跳过）")
        total = sum(f.stat().st_size for f in exe.parent.rglob("*") if f.is_file()) \
            if onedir else exe.stat().st_size
        print(f"\n完成：{exe}（整个目录 {total / 1024 / 1024:.1f} MB）")
        return 0
    print("\n打包似乎没有产出 exe，请看上面 PyInstaller 的输出。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
