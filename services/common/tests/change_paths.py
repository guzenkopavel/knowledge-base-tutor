"""Locate the accepted v1 contract before or after SDD archival."""
from pathlib import Path


def memory_api_change(root: Path) -> Path:
    changes = root / 'KnowledgeBase/SDD/changes'
    current = changes / 'memory-api-v1'
    if current.is_dir():
        return current
    archived = sorted(path for path in (changes / 'archive').glob('????-??-??-memory-api-v1') if path.is_dir())
    if len(archived) != 1:
        raise FileNotFoundError('expected exactly one archived memory-api-v1 change')
    return archived[0]
