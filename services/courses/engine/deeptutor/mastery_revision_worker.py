"""Run one native revision tool in the isolated provider environment.

Invoked only by the private revision transport. No model or network calls.
"""
import asyncio
import json
import sys

from deeptutor.capabilities.mastery.tools import MasteryReviseTool


async def main():
    request = json.load(sys.stdin)
    result = await MasteryReviseTool().execute(**request)
    print(json.dumps({"success": result.success, "content": result.content}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
