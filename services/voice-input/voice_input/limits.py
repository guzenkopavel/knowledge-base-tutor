"""Text resource limits mirrored by @voice/voice-protocol/input-limits."""
MAX_UTTERANCE_CHARS = 65_536
INPUT_TOO_LONG = 'Реплика слишком длинная для одного запроса. Разделите рассказ на несколько частей: обрезанный текст не отправлен.'

class UtteranceTooLong(ValueError):
    pass

def checked_text(text):
    # Match JavaScript string.length, including supplementary Unicode characters.
    if len(text.encode('utf-16-le')) // 2 > MAX_UTTERANCE_CHARS:
        raise UtteranceTooLong(INPUT_TOO_LONG)
    return text
