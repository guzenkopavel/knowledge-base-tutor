"""Serve the selected immutable pilot web build with the normal Courses API."""
import os
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles
from starlette.routing import Mount
from services.courses.http import create_app

app = create_app()
web = Path(os.environ["COURSES_LATENCY_WEB"]).resolve()
if not (web / "index.html").is_file():
    raise ValueError("Missing pilot web build")
mounts = [r for r in app.routes if isinstance(r, Mount) and r.path == ""]
if len(mounts) != 1:
    raise ValueError("Unexpected static mount")
mounts[0].app = StaticFiles(directory=web, html=True)
if __name__ == "__main__":
    port = int(os.environ["COURSES_LATENCY_PORT"])
    if port not in (19750, 19950):
        raise ValueError("Invalid port")
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="error")
