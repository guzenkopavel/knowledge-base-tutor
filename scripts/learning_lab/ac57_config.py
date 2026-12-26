"""Names for isolated AC-57 test databases only."""

import os
import re


def instance():
    name = os.environ.get("AC57_INSTANCE", "ac57-tests")
    if not re.fullmatch(r"ac57-tests(?:-[a-z0-9]{1,20})?", name):
        raise ValueError("AC57_INSTANCE must name an isolated ac57-tests instance")
    return name
