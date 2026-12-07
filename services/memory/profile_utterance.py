"""Conservative identity of utterances for duplicate evidence protection."""
import re


def utterance_words(text):
    """Same words in a different order do not establish independence."""
    return tuple(sorted(re.findall(r'\w+', text.lower())))
