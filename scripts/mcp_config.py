"""Print a ready-to-copy local MCP host configuration with absolute paths."""
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
print(json.dumps({'mcpServers': {'time-agent': {
    'command': sys.executable,
    'args': [str(root / 'scripts' / 'run_mcp.py')],
}}}, ensure_ascii=False, indent=2))
