"""Closed set of private dialogue campaigns. Never accept arbitrary paths."""
import os
from pathlib import Path


def campaign(env=None):
    env = os.environ if env is None else env
    name = env.get("COURSES_DIALOGUE_CAMPAIGN", "dialogue1")
    matrix = env.get("COURSES_MATRIX_APPROVED") == "1"
    matrix3 = env.get("COURSES_MATRIX3_APPROVED")
    generation = env.get("COURSES_MATRIX3_GENERATION")
    if generation != ("r1" if name == "matrix3" else None):
        raise ValueError("Invalid Matrix3 generation")
    if matrix3 not in (None, "1"):
        raise ValueError("Invalid Matrix3 selector")
    if (matrix3 == "1") != (name == "matrix3"):
        raise ValueError("Matrix3 requires explicit isolated approval")
    if matrix3 == "1" and (env.get("COURSES_MATRIX_APPROVED") is not None or
        any(env.get(k) == "1" for k in ("COURSES_DIALOGUE_MODE", "COURSES_VOICE_MEMORY_MODE",
            "COURSES_QUALITY_APPROVED", "COURSES_TTS_COMPARE_RESUME", "COURSES_TTS_BUNDLE",
            "COURSES_LATENCY_DRY")) or env.get("COURSES_QUALITY_TAIL") is not None):
        raise ValueError("Matrix3 cannot use another campaign mode")
    tail = env.get("COURSES_QUALITY_TAIL")
    if tail not in (None, "1"):
        raise ValueError("Invalid quality campaign selector")
    if matrix != (name == "matrix2") or (matrix and env.get("COURSES_QUALITY_APPROVED") == "1"):
        raise ValueError("Matrix campaign requires explicit isolated approval")
    if matrix and (env.get("COURSES_DIALOGUE_MODE") == "1" or env.get("COURSES_VOICE_MEMORY_MODE") == "1"):
        raise ValueError("Matrix cannot use another campaign mode")
    if name in ("voice-memory3-A", "voice-memory3-D", "voice-memory4-A", "voice-memory4-D", "voice-memory5-A", "voice-memory5-D") and env.get("COURSES_VOICE_MEMORY_MODE") != "1":
        raise ValueError("Voice Memory campaign requires explicit approval")
    if name in ("voice-memory5-A","voice-memory5-D") and (
        env.get("COURSES_DIALOGUE_MODE")!="1" or env.get("COURSES_VOICE_MEMORY_MODE")!="1"
        or any(env.get(k)=="1" for k in ("COURSES_MATRIX_APPROVED","COURSES_QUALITY_APPROVED",
              "COURSES_TTS_COMPARE_RESUME","COURSES_TTS_BUNDLE","COURSES_LATENCY_DRY"))):
        raise ValueError("Voice Memory requires isolated approval")
    quality = name in ("quality1-A", "quality1-D", "quality2-A", "quality2-D")
    if quality != (env.get("COURSES_QUALITY_APPROVED") == "1"):
        raise ValueError("Quality campaign requires explicit approval")
    if (tail == "1") != (name in ("quality2-A", "quality2-D")):
        raise ValueError("Quality tail requires its own campaign")
    if quality and (env.get("COURSES_DIALOGUE_MODE") != "1" or
                    any(env.get(k) == "1" for k in ("COURSES_MATRIX_APPROVED", "COURSES_VOICE_MEMORY_MODE",
                        "COURSES_TTS_COMPARE_RESUME", "COURSES_TTS_BUNDLE", "COURSES_LATENCY_DRY"))):
        raise ValueError("Quality requires isolated dialogue mode")
    if name not in ("dialogue1", "dialogue2", "dialogue3", "voice-memory1-A", "voice-memory1-D", "voice-memory2-A", "voice-memory2-D", "voice-memory3-A", "voice-memory3-D", "voice-memory4-A", "voice-memory4-D", "voice-memory5-A", "voice-memory5-D", "quality1-A", "quality1-D", "quality2-A", "quality2-D", "matrix2", "matrix3"):
        raise ValueError("Unknown dialogue campaign")
    return name


def directory(env=None):
    name = campaign(env)
    return Path.home() / ".local/share/persea-tts-pilot/ll5" / ("matrix3-r1" if name == "matrix3" else name)
