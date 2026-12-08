# -*- coding: utf-8 -*-
import os
import sys
import tempfile
from pathlib import Path

BACKEND = str(Path(__file__).resolve().parents[1] / "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

# db 模块在收集期即被导入并冻结 TIRECURE_DATA；须在任何测试模块导入前
# 给出可写默认路径，避免落到容器内不可写的 /data。
os.environ.setdefault(
    "TIRECURE_DATA",
    os.environ.get("TIRECURE_TEST_DATA") or tempfile.mkdtemp(prefix="tirecure-test-"),
)
