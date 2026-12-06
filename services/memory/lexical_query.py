"""Conservative normalization for natural-language lexical search.

Recognized Russian question wrappers are removed; quoted and operator queries
keep their PostgreSQL websearch meaning. Semantic providers receive the original.
"""
import re

_QUESTION = re.compile(r'^\s*что\s+известно\s+(?:о|об|про)\s+(.+?)\s*\??\s*$', re.IGNORECASE)
_POSSESSIVE_QUESTION = re.compile(
    r'^\s*(?:какой|какая|какое|какие)\s+(?:мой|моя|моё|мое|мои)\s+(.+?)\s*\?'
    r'\s*(?:ответь\s+одним\s+словом\s*[.!]?)?\s*$', re.IGNORECASE)


def has_websearch_constraints(query):
    """Recognize explicit operators that semantic similarity cannot enforce."""
    return isinstance(query, str) and ('"' in query or
        bool(re.search(r'(?:^|\s)-\S|\bOR\b', query)))


def lexical_query(query):
    if not isinstance(query, str) or any(ch in query for ch in ('"', '-', ':')):
        return query
    if re.search(r'\bOR\b', query):
        return query
    match = _QUESTION.fullmatch(query) or _POSSESSIVE_QUESTION.fullmatch(query)
    return match.group(1).strip() if match and match.group(1).strip() else query
