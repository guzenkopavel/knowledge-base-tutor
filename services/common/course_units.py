"""Opaque unit identifiers shared by the Courses writer and Memory reader."""

import json
from hashlib import sha256


def _hash(parts):
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def unit_id(source, revision, ordinal):
    # Keep existing v1 deliveries readable. A revised source starts a new series.
    return _hash([source, ordinal] if revision == 1 else [source, revision, ordinal])


def unit_tag(unit):
    return ("c" + _hash([unit]))[:32]
