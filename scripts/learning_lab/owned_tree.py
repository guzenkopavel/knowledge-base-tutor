"""Remove a verified session-owned temporary tree, including read-only SDK directories."""

import os
import shutil
import stat
from pathlib import Path


def remove_owned_tree(root: Path) -> None:
    """Call only after verifying the session's ownership marker and root location."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        # Change directory permissions only. Never chmod files or follow symlinks,
        # which may point outside the session or into a shared SDK checkout.
        for _, _, _, directory in os.fwalk(".", topdown=True, follow_symlinks=False, dir_fd=fd):
            info = os.fstat(directory)
            if info.st_uid != os.getuid() or not stat.S_ISDIR(info.st_mode):
                raise ValueError("Unowned directory in temporary lab")
            os.fchmod(directory, stat.S_IMODE(info.st_mode) | stat.S_IWUSR | stat.S_IXUSR)
    finally:
        os.close(fd)
    shutil.rmtree(root)
