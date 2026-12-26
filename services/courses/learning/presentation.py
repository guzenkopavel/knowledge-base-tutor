"""Keep internal tool protocol out of learner-facing text."""

import html
import re

_TOOL = re.compile(r"\b(?:mastery_(?:quiz|grade|assess|status|skip_question|build|revise)|ask_user|"
                   r"teaching_strategy|probe_first|goalId|knowledge_point_id|presentation_id|"
                   r"criterionId|optionId|requestKey|contextVersion)\b|\[\[answer:[^\]]*\]\]", re.IGNORECASE)

_TECHNICAL = re.compile(
    r"```|~~~|<!doctype\s+html|<!--|</?[a-z][\w:-]*(?:\s+[^<>]*?)?/?>|"
    r"(?m:^\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?|from\s+[\w.]+\s+import\s+\w+)\s*$)|"
    r"\b(?:(?:async\s+)?def\s+\w+\s*\(|class\s+\w+\s*\(|"
    r"(?:const|let|var)\s+\w+\s*=|function\s+\w+\s*\(|"
    r"(?:print|exec|eval|require)\s*\(|(?:curl|wget)\s+https?://|"
    r"select\s+[^\n;]{1,100}\s+from\s+[\w.]+|"
    r"(?:python|node|bash|sh)\s+(?:-c|-m)\s+)|"
    r"\{\s*[\"'][\w.-]+[\"']\s*:\s*|"
    r"(?:^|\n)\s*(?:export\s+)?[A-Z][A-Z0-9_]*(?:_KEY|_TOKEN|_PASSWORD|_URL)\s*=|"
    r"(?:^|\n)\s*(?:api_key|access_token|password|system_prompt)\s*[:=]",
    re.IGNORECASE,
)


def unsafe_teacher_content(text):
    """Identify explicit code, markup and configuration in public teacher text."""
    return isinstance(text, str) and bool(_TECHNICAL.search(html.unescape(text)))


def safe_teacher_text(text):
    if not isinstance(text, str) or unsafe_teacher_content(text):
        return ""
    text = re.sub(r"\[\[answer:[^\]]*\]\]", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*\((?:probe|teach|practice|assess|review)\)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bteaching_strategy\s*:\s*[\w-]+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*\((?:goalId|knowledge_point_id|presentation_id|criterionId|optionId|requestKey|contextVersion)"
                  r"\s*[:=]\s*[\w.-]+\)", "", text, flags=re.IGNORECASE)
    if not _TOOL.search(text):
        return text
    text = re.sub(r"```[\s\S]*?```", lambda m: "" if _TOOL.search(m[0]) else m[0], text)
    return "\n".join(line for line in text.splitlines() if not _TOOL.search(line)).strip()


def safe_intent_text(text):
    """Schedule and language facts are projected from confirmed fields only."""
    text = safe_teacher_text(text)
    temporal = re.compile(r"\b(?:час(?:а|ов|ы)?|минут(?:а|ы|у)?|мин|ч|недел\w*|"
                          r"сесси\w*|заняти\w*|полчаса|окн\w*|расписани\w*|"
                          r"hours?|minutes?|mins?|weekly|sessions?|schedule|"
                          r"язык\w*|languages?|английск\w*|русск\w*|EN|RU)\b", re.IGNORECASE)
    text = re.sub(r"\b(мин|ч|mins?)\.(?=\s)", r"\1", text, flags=re.IGNORECASE)
    # Remove dependent list introductions and instructions to confirm by voice
    # together with their enumerations. Projected schedule facts live in the
    # structured request, including for conversations saved before this filter.
    consent = re.compile(r"\b(?:подтверд\w*|скаж(?:ите|и)|произнес\w*|ответь(?:те)?|"
                         r"confirm|say|tell me)\b.*\b(?:да|голос\w*|yes|voice)\b|"
                         r"\b(?:пожалуйста[, ]+)?подтверд\w*[, ]+хотите ли\b|"
                         r"\bесли да\b.*\b(?:скаж\w*|ответ\w*)", re.IGNORECASE)
    text = re.sub(r"(?:пожалуйста[, ]+)?подтверд\w*[, ]+хотите ли[^:\n]{0,100}:"
                  r"[\s\S]*?(?=\n\s*\n|$)", "", text, flags=re.IGNORECASE)
    lines = []
    for line in re.split(r"\n+", text):
        line = re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", line).strip()
        if not line or re.fullmatch(r"[\d\s.,:;()\-]+", line):
            continue
        if line.endswith(":") or consent.search(line):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            sentence = sentence.strip()
            if (sentence and not temporal.search(sentence) and not consent.search(sentence)
                    and not re.fullmatch(r"[\d\s.,:;()\-]+", sentence)):
                lines.append(sentence)
    return " ".join(lines)
