"""Run the stock CLI. Inherited stdin is a pipe held only by the lease owner."""

import os
import runpy
import sys
import threading


def quiz_result_category(result):
    """Return a fixed diagnostic code without exposing native text or answer keys."""
    if not result.success:
        text = result.content if isinstance(result.content, str) else ""
        for prefix, code in (
            ("mastery_quiz needs", "missing_contract"),
            ("Unknown objective", "unknown_objective"),
            ("mastery_quiz.question_type", "question_type"),
            ("mastery_quiz.options", "options"),
            ("Choice ", "options"),
            ("Two or more choice", "options"),
            ("Visual practice is unavailable", "visual_unavailable"),
        ):
            if text.startswith(prefix):
                return code
        return "native_refused"
    receipt = (result.metadata or {}).get("mastery_quiz") or {}
    if receipt.get("status") == "registered" and receipt.get("question_id"):
        return "registered"
    return "already_pending" if receipt.get("status") == "already_pending" else "missing_receipt"


def install_tool_gate():
    """Guard native tool methods, including direct calls and registry aliases."""
    import asyncio
    import json
    import urllib.request

    from deeptutor.capabilities.mastery import tools
    from deeptutor.runtime.registry.tool_registry import ToolRegistry
    from deeptutor.services.mcp.manager import MCPToolAdapter

    url = os.environ["PERSEA_TOOL_GATE_URL"]
    token = os.environ["PERSEA_TOOL_GATE_TOKEN"]
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    study = {"mastery_status", "mastery_skip_question", "mastery_quiz", "mastery_grade", "mastery_assess"}

    def authorize(name, kwargs, direct=False, ticket=False, receipt=False):
        # Native runtime injects private callbacks and locks. Only the trusted
        # identity fields and model-visible arguments cross the guard boundary.
        args = {k: v for k, v in kwargs.items()
                if (not k.startswith("_") and k != "event_sink")
                or k in {"_mastery_path_id", "_session_id", "_turn_id"}}
        request = urllib.request.Request(url, data=json.dumps({"name": name, "args": args, "direct": direct}).encode(),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"}, method="POST")
        try:
            with opener.open(request, timeout=20) as response:
                if ticket and response.status == 200:
                    return json.load(response).get("ticket")
                if receipt and response.status == 200:
                    return json.load(response)
                return response.status == 200
        except Exception:  # noqa: BLE001 - any transport failure must deny execution
            return False

    def wrap(name, method):
        async def guarded(self, **kwargs):
            direct = name == "mastery_grade" and kwargs.get("_mastery_session_mode") is None
            if name not in study or (not direct and kwargs.get("_mastery_session_mode") != "study"):
                raise PermissionError("tool_not_authorized")
            authorization = await asyncio.to_thread(authorize, name, kwargs, direct, receipt=name == "mastery_quiz")
            if not authorization:
                raise PermissionError("tool_not_authorized")
            presentation = kwargs.pop("presentation_id", None) if name == "mastery_quiz" else None
            if name == "mastery_quiz":
                presentation = authorization.get("presentation_id") or presentation
                # The gateway's field references authorize the card. The pinned
                # native tool has no such parameter.
                kwargs.pop("field_ids", None)
            def report(code):
                return authorize("mastery_quiz_result", {
                    "_session_id": kwargs.get("_session_id"), "_turn_id": kwargs.get("_turn_id"),
                    "_mastery_path_id": kwargs.get("_mastery_path_id"), "code": code})

            try:
                result = await method(self, **kwargs)
            except Exception:
                if name == "mastery_quiz":
                    await asyncio.to_thread(report, "exception")
                raise
            if presentation and result.success:
                receipt = result.metadata.get("mastery_quiz") or {}
                if receipt.get("status") == "registered" and receipt.get("question_id"):
                    confirmed = await asyncio.to_thread(authorize, "mastery_quiz_confirm", {
                        "_session_id": kwargs.get("_session_id"), "_turn_id": kwargs.get("_turn_id"),
                        "_mastery_path_id": kwargs.get("_mastery_path_id"),
                        "presentation_id": presentation, "question_id": receipt["question_id"]})
                    if not confirmed:
                        await asyncio.to_thread(report, "confirm_rejected")
                        return result
            if name == "mastery_quiz":
                code = quiz_result_category(result)
                if code == "registered" and not presentation:
                    code = "missing_link"
                await asyncio.to_thread(report, code)
            return result
        return guarded

    for name, cls in vars(tools).items():
        if isinstance(cls, type) and name.startswith("Mastery") and name.endswith("Tool") and "execute" in cls.__dict__:
            instance = cls()
            tool_name = instance.get_definition().name
            cls.execute = wrap(tool_name, cls.execute)

    original = ToolRegistry.execute
    mcp_names = {"mcp_persea_lesson_options", "mcp_persea_lesson_present", "mcp_persea_lesson_observe"}
    async def registry_execute(self, name, /, **kwargs):
        lesson = mcp_names | {"load_tools", "call_tool"}
        if name == "ask_user":
            if not await asyncio.to_thread(authorize, name, kwargs):
                raise PermissionError("tool_not_authorized")
        elif os.getenv("PERSEA_LESSON_MCP") == "1" and name.startswith("mcp_persea_lesson_"):
            # MCPToolAdapter performs the turn-bound authorization below.
            pass
        elif os.getenv("PERSEA_LESSON_MCP") == "1" and name in lesson:
            if not await asyncio.to_thread(authorize, name, kwargs):
                raise PermissionError("tool_not_authorized")
        elif name not in study:
            raise PermissionError("tool_not_authorized")
        return await original(self, name, **kwargs)
    ToolRegistry.execute = registry_execute
    if os.getenv("PERSEA_LESSON_MCP") == "1":
        from deeptutor.agents.loop import pipeline
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline

        # The private server has three small, mutually dependent operations.
        # Preload their schemas through the native provider view so the teacher
        # can see present/observe after discovering an option.
        build_view = pipeline.build_tool_view
        async def scoped_view(*args, **kwargs):
            names = list(kwargs.get("preloaded_names", ()))
            kwargs["preloaded_names"] = names + sorted(mcp_names)
            return await build_view(*args, **kwargs)
        pipeline.build_tool_view = scoped_view

        augment = AgenticLoopPipeline._augment_tool_kwargs
        def scoped_augment(self, name, args, context):
            kwargs = augment(self, name, args, context)
            if name in {"mcp_persea_lesson_options", "mcp_persea_lesson_present", "mcp_persea_lesson_observe"}:
                kwargs["_session_id"] = context.session_id
                kwargs["_turn_id"] = str(context.metadata.get("turn_id", ""))
            return kwargs
        AgenticLoopPipeline._augment_tool_kwargs = scoped_augment
        definition = MCPToolAdapter.get_definition
        def public_definition(self):
            result = definition(self)
            schema = result.raw_parameters
            if result.name in mcp_names:
                schema.get("properties", {}).pop("scopeTicket", None)
                if "required" in schema:
                    schema["required"] = [k for k in schema["required"] if k != "scopeTicket"]
            return result
        MCPToolAdapter.get_definition = public_definition
        execute_mcp = MCPToolAdapter.execute
        async def scoped_mcp(self, **kwargs):
            name = self.get_definition().name
            if name not in {"mcp_persea_lesson_options", "mcp_persea_lesson_present", "mcp_persea_lesson_observe"}:
                raise PermissionError("tool_not_authorized")
            token = await asyncio.to_thread(authorize, name, kwargs, False, True)
            if not token:
                raise PermissionError("tool_not_authorized")
            kwargs.pop("_session_id", None)
            kwargs.pop("_turn_id", None)
            kwargs["scopeTicket"] = token
            return await execute_mcp(self, **kwargs)
        MCPToolAdapter.execute = scoped_mcp


def watch(fd):
    try:
        while os.read(fd, 1):
            pass
    finally:
        os._exit(1)


if __name__ == "__main__":
    # Keep a reference to the open file description holding flock for the
    # lifetime of the child, even on abrupt death of the parent worker.
    lock = int(sys.argv.pop(1))
    if lock >= 0:
        os.set_inheritable(lock, False)
    threading.Thread(target=watch, args=(os.dup(0),), daemon=True).start()
    if os.getenv("PERSEA_TOOL_GATE_URL"):
        install_tool_gate()
    runpy.run_module("deeptutor_cli", run_name="__main__", alter_sys=True)
