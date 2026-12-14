# pi.agrc

Pi coding agent ported to AgenArc (`.agrc` bundle).

## Features
- Core tools (`scripts/tools.py`): `read`, `write`, `edit`, `bash`, `grep`, `find`, `ls`
- Pre-LLM guard (`scripts/compact_guard.py`): folds oversized old tool outputs, checks token threshold, and handles recoverable `finish_reason="length"` retries (`isRecoverableLength`)
- Compaction SubGraph (`sub/compact.agrc`): auto-mounted at `compact.*`, summarizes older turns at safe `user` or bounded `assistant` boundaries with deterministic `read_files`/`modified_files` tracking, and writes compacted history back to `ctx.chat_history`

## Usage
```bash
agenarc pi.agrc --tui
agenarc pi.agrc -i '{"payload": "List files in this directory"}'
agenarc pi.agrc --gui
```
