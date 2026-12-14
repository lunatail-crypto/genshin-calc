# -*- coding: utf-8 -*-
"""원신 육성 계산기 exe 만들기. PyInstaller 필요: pip install pyinstaller
결과: dist 폴더 안의 원신육성계산기_v<버전>.exe"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "genshin_app.py"), encoding="utf-8") as f:
    VERSION = re.search(r'^VERSION = "([^"]+)"', f.read(), re.M).group(1)

name = "원신육성계산기_v" + VERSION
sys.exit(subprocess.call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
                          "--name", name, "--add-data", "index.html" + os.pathsep + ".", "genshin_app.py"], cwd=HERE))
