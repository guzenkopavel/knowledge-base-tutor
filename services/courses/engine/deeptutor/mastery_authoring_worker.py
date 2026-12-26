"""Execute the native build tool in a confined provider process."""
import asyncio
import json
import sys

from deeptutor.capabilities.mastery.tools import (
    MasteryBuildTool,
    _parse_modules_with_refs,
)


async def main():
    request = json.load(sys.stdin)
    if request.pop("_plan_only", False):
        modules, refs, error = _parse_modules_with_refs(request["modules"], request["_mastery_path_id"], 0)
        mapping = {point.id: {"client_ref": refs[point.id].client_ref, "module_id": module.id}
                   for module in modules for point in module.knowledge_points}
        print(json.dumps({"mapping": mapping, "error": error}, ensure_ascii=False))
        return
    result = await MasteryBuildTool().execute(**request)
    print(json.dumps({"success": result.success, "content": result.content}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
