from voice_input.hypothesis import HypothesisAssembler

def observe(a,text,final=False,full=True,start=0,end=1000):
    return a.observe(text,final=final,full=full,start=start,end=end)

def test_two_complete_agreements_preserve_negation_numbers_and_mixed_terms():
    a=HypothesisAssembler()
    assert observe(a,'Не deploy 15 servers')['stablePrefix']==''
    h=observe(a,'Не deploy 15 servers')
    assert h['stablePrefix']=='не deploy 15 servers' and h['full']
    h=observe(a,'Deploy 50 servers')
    assert h['stablePrefix']=='' and h['revision']==2

def test_rolling_tail_is_never_complete_and_segment_history_is_kept():
    a=HypothesisAssembler()
    observe(a,'Проверь API.',final=True)
    h=observe(a,'and OpenRouter',start=1000,end=3000)
    assert h['text']=='Проверь API. and OpenRouter' and h['full']
    assert not observe(a,'only the last eight seconds',full=False)['full']
    a.invalidate()
    assert observe(a,'Новое продолжение')['stablePrefix']==''

def test_missing_audio_range_cannot_speculate():
    a=HypothesisAssembler()
    assert not observe(a,'Текст',start=None)['full']

def test_long_full_hypothesis_and_stable_prefix_are_not_truncated():
    a=HypothesisAssembler()
    text='начало '+('русский API OpenRouter '*300)+'конец'
    assert observe(a,text)['text']==text
    h=observe(a,text)
    assert h['text']==text and h['full'] and h['stablePrefix']==text.casefold()


def test_hypothesis_overflow_is_explicit_instead_of_truncated():
    import pytest
    with pytest.raises(ValueError,match='слишком длин'):
        observe(HypothesisAssembler(),'я'*65537)


def test_unicode_limit_matches_javascript_utf16_units():
    import pytest
    a=HypothesisAssembler()
    assert len(observe(a,'😀'*32768)['text'])==32768
    with pytest.raises(ValueError,match='слишком длин'):
        observe(a,'😀'*32769)


def test_normalization_expansion_can_disable_speculation_without_rejecting_full_input():
    a=HypothesisAssembler();text='İ'*65536
    observe(a,text)
    h=observe(a,text)
    assert h['text']==text and h['full'] and h['stablePrefix']==''
