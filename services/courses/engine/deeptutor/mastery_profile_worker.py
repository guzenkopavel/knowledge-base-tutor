"""Initialize a native path's target from a supplied course goal."""
import asyncio
import json
import sys

from deeptutor.capabilities.mastery.tools import MasteryProfileTool


async def main():
    request = json.load(sys.stdin)
    result = await MasteryProfileTool().execute(
        _mastery_path_id=request["path"], _session_id=request["session"],
        _turn_id=request["turn"], target_level=request["target"],
    )
    print(json.dumps({"success": result.success}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
