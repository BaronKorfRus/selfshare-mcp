"""Compatibility entry point. The portable client is also available over MCP."""
from pathlib import Path
import runpy

_helper = Path(__file__).resolve().parents[1] / ".agents/skills/share-publish/scripts/video_upload.py"
if __name__ == "__main__":
    runpy.run_path(str(_helper), run_name="__main__")
else:
    _module = runpy.run_path(str(_helper))
    send_file = _module["send_file"]
    main = _module["main"]
