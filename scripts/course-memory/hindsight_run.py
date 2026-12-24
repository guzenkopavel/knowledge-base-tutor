"""Start the isolated local Hindsight container with settings from the project compose file."""

import os
import subprocess
from pathlib import Path

env = os.environ.copy()
pairs = dict(
    l.split("=", 1)
    for l in Path(os.getenv("COURSES_ROUTER_ENV", ".env")).read_text().splitlines()
    if l.startswith("OPENROUTER_")
)
db = os.environ["HINDSIGHT_FENCE_DATABASE_URL"].replace(
    "127.0.0.1:18639", "persea-mv-pg:5432"
)
subs = {
    "HINDSIGHT_DATABASE_URL": db,
    "HINDSIGHT_LLM_BASE_URL": "https://openrouter.ai/api/v1",
    "HINDSIGHT_LLM_MODEL": pairs["OPENROUTER_LLM_MODEL"],
    "HINDSIGHT_LLM_API_KEY": pairs["OPENROUTER_API_KEY"],
    "HINDSIGHT_EMBEDDINGS_BASE_URL": "https://openrouter.ai/api/v1",
    "HINDSIGHT_EMBEDDINGS_MODEL": "openai/text-embedding-3-small",
    "HINDSIGHT_EMBEDDINGS_DIMENSIONS": "1536",
    "HINDSIGHT_EMBEDDINGS_API_KEY": pairs["OPENROUTER_API_KEY"],
    "HINDSIGHT_REFLECT_LLM_EXTRA_BODY": '{"reasoning":{"enabled":false}}',
}
section = (
    Path("compose.yaml")
    .read_text()
    .split("  hindsight:\n", 1)[1]
    .split("    depends_on:", 1)[0]
)
image = section.split("image: ")[1].splitlines()[0]
args = [
    "docker",
    "run",
    "--rm",
    "-d",
    "--name",
    "persea-mv-hs",
    "--network",
    "persea-mv-net",
    "-p",
    "127.0.0.1:18641:8888",
]
for line in section.splitlines():
    if line.strip().startswith("HINDSIGHT_API_"):
        k, v = line.strip().split(": ", 1)
        env[k] = subs[v[2:].split(":")[0]] if v.startswith("${") else v.strip('"')
        args.extend(["-e", k])
if not image.startswith("ghcr.io/vectorize-io/hindsight-api@sha256:"):
    raise ValueError("Expected pinned Hindsight image")
subprocess.run(args + [image], env=env, check=True)
