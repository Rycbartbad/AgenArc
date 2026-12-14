"""
euchea 结果解析与落盘脚本（由 Script_Node 通过 agrc://scripts/save_output.py 执行）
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

raw_resp = _inputs.get("input") or _inputs.get("content") or ""
saved = processor.parse_response_and_save(str(raw_resp))
file_lines = "\n".join(f"- `{f}`" for f in saved) if saved else "- （未检测到可写入的代码块）"

_result = {
    "content": f"已生成并保存 **{len(saved)}** 个文件：\n\n{file_lines}",
    "data": {
        "success": True,
        "saved_count": len(saved),
        "output_dir": str(processor.OUTPUT_DIR),
        "files": saved,
    },
    "attachments": [{"name": Path(f).name, "path": str(f)} for f in saved],
}
