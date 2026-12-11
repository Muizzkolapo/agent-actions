from pathlib import Path
from typing import Any

from agent_actions import udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def publish_notes(data: list[dict[str, Any]], output_dir: str) -> list[dict[str, Any]]:
    lines = [f"## {item['headline']}\n\n{item['body']}\n" for item in data]
    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "RELEASE_NOTES.md").write_text("\n".join(lines), encoding="utf-8")
    return data
