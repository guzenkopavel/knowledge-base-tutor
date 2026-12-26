"""Narrow cleanup for a newly created, owned matrix PostgreSQL container.

No volume inventory or volume removal command is permitted. Docker removes
only anonymous volumes attached to the verified container on container rm -v.
"""
from datetime import datetime, timezone
import json
import re
import subprocess
from uuid import UUID

from coordinator import GlobalStop

DATA = "/var/lib/postgresql/data"
INIT = "/docker-entrypoint-initdb.d/01-provision.sh"
HEX = re.compile(r"[0-9a-f]{64}\Z")
CONTAINER_FORMAT = (
    '{"id":{{json .Id}},"name":{{json .Name}},"created":{{json .Created}},'
    '"labels":{{json .Config.Labels}},"declared":{{json .Config.Volumes}},'
    '"image":{{json .Config.Image}},"mounts":{{json .Mounts}},'
    '"binds":{{json .HostConfig.Binds}},"hostMounts":{{json (index .HostConfig "Mounts")}},'
    '"volumesFrom":{{json (index .HostConfig "VolumesFrom")}}}'
)
VOLUME_FORMAT = ('{"name":{{json .Name}},"created":{{json .CreatedAt}},'
                 '"labels":{{json .Labels}},"driver":{{json .Driver}},"scope":{{json .Scope}}}')


def require(ok, message):
    if not ok:
        raise GlobalStop(message)


def call(args, run):
    try:
        return run(["docker", *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GlobalStop("Docker cleanup unproven") from exc


def inspect(args, run):
    result = call(args, run)
    require(result.returncode == 0, "Docker inspection unproven")
    try:
        value = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise GlobalStop("Invalid Docker inspection") from exc
    require(isinstance(value, dict), "Invalid Docker inspection")
    return value


def instant(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None, "Invalid Docker timestamp")
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError) as exc:
        raise GlobalStop("Invalid Docker timestamp") from exc


def cleanup_pg(name, owner, armed, provision, run=None, *, preserve=False):
    """Call only for a container name already found by the container inventory.

    armed means this lifecycle passed its pre-start absence check and issued a
    fresh random owner for this start. Never use this for an inherited runtime.
    """
    run = run or subprocess.run
    try:
        parsed = UUID(owner)
        valid_owner = str(parsed) == owner and parsed.version == 4
    except (ValueError, TypeError, AttributeError):
        valid_owner = False
    require(armed is True and valid_owner, "Fresh container ownership unproven")
    c = inspect(["container", "inspect", "--format", CONTAINER_FORMAT, name], run)
    require(isinstance(c.get("id"), str) and HEX.fullmatch(c["id"])
            and c.get("name") == "/" + name and isinstance(c.get("labels"), dict)
            and c["labels"].get("persea.diag") == owner
            and c.get("image") == "pgvector/pgvector:pg17"
            and c.get("declared") == {DATA: {}}
            and c.get("binds") == [str(provision) + ":" + INIT + ":ro"]
            and c.get("hostMounts") in (None, []) and c.get("volumesFrom") in (None, []),
            "Container or implicit mount ownership unproven")
    mounts = c.get("mounts")
    require(isinstance(mounts, list) and len(mounts) == 2
            and all(isinstance(m, dict) for m in mounts), "Unexpected container mounts")
    volumes = [m for m in mounts if m.get("Type") == "volume"]
    binds = [m for m in mounts if m.get("Type") == "bind"]
    require(len(volumes) == len(binds) == 1, "Unexpected container mounts")
    volume, bind = volumes[0], binds[0]
    vn = volume.get("Name")
    require(isinstance(vn, str) and HEX.fullmatch(vn)
            and volume.get("Destination") == DATA and volume.get("RW") is True
            and volume.get("Driver") == "local"
            and bind.get("Destination") == INIT and bind.get("Source") == str(provision)
            and bind.get("RW") is False, "Unexpected container mount")
    v = inspect(["volume", "inspect", "--format", VOLUME_FORMAT, vn], run)
    require(v.get("name") == vn and v.get("driver") == "local" and v.get("scope") == "local"
            and isinstance(v.get("labels"), dict)
            and "com.docker.volume.anonymous" in v["labels"],
            "Anonymous volume ownership unproven")
    # Both timestamps come from the same daemon. An implicit volume can be
    # created immediately before or after the container's creation timestamp.
    require(abs((instant(c.get("created")) - instant(v.get("created"))).total_seconds()) <= 120,
            "Volume is not fresh")
    # An unproven background drain requires preserving the database volume.
    args = ["container", "rm", "--force"] + ([] if preserve else ["--volumes"]) + [c["id"]]
    removed = call(args, run)
    require(removed.returncode == 0, "Container removal unproven")
    result = call(["volume", "inspect", "--format", VOLUME_FORMAT, vn], run)
    if preserve:
        require(result.returncode == 0, "Retained volume inspection unproven")
        try:
            retained = json.loads(result.stdout)
        except (TypeError, ValueError) as exc:
            raise GlobalStop("Retained volume inspection unproven") from exc
        require(retained == v, "Retained volume identity changed")
        return True
    # Docker may report an in-use anonymous volume without removing it.
    # Accept only the specific not-found error for this exact name.
    pattern = (r"(?:Error(?: response from daemon)?:\s*)?(?:get\s+" + vn
               + r":\s*no such volume|no such volume:\s*" + vn + r")\s*")
    require(result.returncode != 0 and re.fullmatch(pattern, result.stderr.strip(), re.I),
            "Anonymous volume removal unproven")
    return False

def cleanup_other(kind, name, owner, run=None):
    """Remove only the exact owned container/network; never request volume removal."""
    run = run or subprocess.run
    require(kind in ("container", "network"), "Invalid cleanup resource")
    labels = ".Config.Labels" if kind == "container" else ".Labels"
    fmt = '{"id":{{json .Id}},"labels":{{json ' + labels + '}}}'
    c = inspect([kind, "inspect", "--format", fmt, name], run)
    require(isinstance(c.get("id"), str) and HEX.fullmatch(c["id"])
            and isinstance(c.get("labels"), dict) and c["labels"].get("persea.diag") == owner,
            "Docker resource ownership unproven")
    args = [kind, "rm", "--force", c["id"]] if kind == "container" else [kind, "rm", c["id"]]
    require(call(args, run).returncode == 0, "Docker cleanup unproven")
