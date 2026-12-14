"""
euchea 预处理入口脚本（由 Script_Node 通过 agrc://scripts/preprocess.py 执行）
支持通过环境变量 EUCHEA_WATCH_DIR / EUCHEA_OUTPUT_DIR 覆盖默认目录。
"""

import os
import sys
from pathlib import Path

_scripts_dir = Path(context.get("_bundle_path")) / "scripts"
if str(_scripts_dir) not in sys.path:
    sys.path.insert(0, str(_scripts_dir))

import processor  # noqa: E402

if os.environ.get("EUCHEA_WATCH_DIR"):
    processor.WATCH_DIR = Path(os.environ["EUCHEA_WATCH_DIR"])
if os.environ.get("EUCHEA_OUTPUT_DIR"):
    processor.OUTPUT_DIR = Path(os.environ["EUCHEA_OUTPUT_DIR"])

_result = processor.build_prompt()
