"""Admission boundary for untrusted profile extraction proposals.

This is not a worker: callers must obtain the dictionary from the authorized
profile owner, and still deliver the resulting candidate with a versioned,
durable owner intent. A matching quote establishes provenance, not truth.
"""
import re

from services.memory.fact_models import Fact
from services.memory.profile_evidence import _source, _valid_source, issue
from services.memory.profile_utterance import utterance_words
from services.memory.scope import ContactNotAuthorized


_FIRST_PERSON = re.compile(r'(?<!\w)(?:я|меня|мне|i)(?!\w)', re.IGNORECASE)
_REPORTED_SPEECH = re.compile(
    r'(?<!\w)(?:твоими\s+словами|с\s+твоих\s+слов|как\s+ты\s+(?:говорил\w*|сказал\w*|выразил\w*)|'
    r'как\s+я\s+(?:уже\s+|ранее\s+|раньше\s+)?(?:говорил\w*|сказал\w*|упоминал\w*|писал\w*)|'
    r'я\s+(?:уже\s+|ранее\s+)(?:говорил\w*|сказал\w*|упоминал\w*|писал\w*)|'
    r'как\s+(?:я\s+)?упоминал\w*\s+(?:ранее|раньше)|'
    r'as\s+i\s+(?:already\s+|previously\s+)?(?:said|mentioned|told\s+you)|'
    r'i\s+(?:already|previously)\s+(?:said|mentioned|told\s+you)|'
    r'you\s+(?:told\s+me|said|claimed)|as\s+you\s+(?:said|put\s+it)|according\s+to\s+you)(?!\w)',
    re.IGNORECASE)
# These references make attribution ambiguous even when a model's independent
# verifier approves the candidate. Keep the filter conservative in both
# direct-assertion and hypothesis paths; it is not a full attribution model.
_THIRD_PARTY = re.compile(
    r'(?<!\w)(?:друг(?:а|у|ом|е|и|ов|ам|ами|ях)?|подруг\w*|'
    r'сестр\w*|брат\w*|мам\w*|пап\w*|родител\w*|коллег\w*|'
    r'сын\w*|доч(?:ь|ери|ерью|ерей|ерям|ерьми|ерях)|'
    r'муж(?:а|у|ем|е|ья|ей|ьям|ьями|ьях)?|'
    r'жен(?:а|ы|е|у|ой|ою|ам|ами|ах)|'
    r'friends?|mothers?|fathers?|parents?|siblings?|sisters?|brothers?|'
    r'colleagues?|coworkers?|sons?|daughters?|husbands?|wives|wife|partners?)(?!\w)',
    re.IGNORECASE)
_UNSAFE_ASSERTION = re.compile(
    r'(?<!\w)(?:не|ни|нет|никогда|никак|вряд|если|возможно|может|кажется|будто|'
    r'представь|допустим|герой|героиня|персонаж|роль|сценарий|пересказ\w*|цитат\w*|цитир\w*|сказал|сказала|рассказал|'
    r'видел|видела|заметил|заметила|узнал|узнала|сестра|брата|брат|мама|папа|'
    r'друг|подруга|коллега|коллеги|сын|дочь|муж|жена|он|она|они|раньше|прежде|когда-то|'
    r'буду|будет|собираюсь|планирую|мечтаю|играл|играла|работал|работала|жил|жила|был|была|'
    r'not|never|no|maybe|perhaps|if|imagine|pretend|character|fiction|paraphras\w*|quot\w*|said|saw|heard|'
    r'sister|brother|colleague|he|she|they|will|previously|formerly|used\s+to)(?!\w)|[?«»“”\"]', re.IGNORECASE)


# A literal span alone does not attribute a quotation, question, role-play,
# or third-party report to the user. This conservative filter also applies to
# hypotheses; it is not a complete semantic attribution classifier.
_UNSAFE_ATTRIBUTION = re.compile(
    r'(?<!\w)(?:цитат\w*|цитир\w*|пересказ\w*|сказал\w*|сказала|рассказал\w*|'
    r'представь|допустим|герой|героиня|персонаж|роль|сценарий|сестра|брата|брат|'
    r'мама|папа|друг|подруга|коллега|коллеги|сын|дочь|муж|жена|он|она|они|'
    r'не|ни|нет|никогда|раньше|прежде|буду|будет|играл|играла|работал|работала|'
    r'quot\w*|paraphras\w*|said|says|character|fiction|imagine|pretend|sister|brother|'
    r'colleague|he|she|they|no|not|never|previously|formerly|will)(?!\w)|[?«»“”"]', re.IGNORECASE)


# The new value in "I misspoke, ... X, not Y" is an affirmative span.
# Keep the ordinary whole-message guards, removing only the disavowed tail
# from the negation scan. Neither the tail nor another sentence is eligible.
_RETRACTED = re.compile(
    r"^(?:я (?:оговорил(?:ся|ась)|ошиб(?:ся|лась))|i (?:misspoke|was mistaken))[,.:]\s*"
    r"(?P<positive>[^.,;!?]{2,160}),\s*(?:а не|not)\s+(?P<old>[-\w ]{1,80})(?:[.!]|$)", re.IGNORECASE)


def _direct_allowed(text, kind, definition, value=None):
    """Conservative guard, not proof of semantic truth or attribution."""
    expected = {'fact': 'stated_fact', 'preference': 'stated_preference'}
    checked = text
    match = _RETRACTED.match(text)
    if (match and value and value in match['positive'] and text.count(value) == 1
            and value not in match['old'] and not _UNSAFE_ASSERTION.search(match['old'])):
        checked = text[:match.end('positive')] + ' ' + text[match.end():]
    return (expected.get(definition.get('purpose')) == kind and _FIRST_PERSON.search(text) is not None
            and _UNSAFE_ASSERTION.search(checked) is None and _THIRD_PARTY.search(text) is None
            and _REPORTED_SPEECH.search(text) is None)


def extract_candidates(engine, bank, sources, definitions):
    """Normalize Hindsight suggestions against caller-supplied pinned sources.

    Neither this function nor a literal quote proves semantic attribution. The
    caller must authorize sources and recheck them before issuing proofs.
    """
    if not isinstance(sources, list) or not 1 <= len(sources) <= 32:
        raise ValueError('invalid extraction sources')
    by_id = {}
    for source in sources:
        if (not isinstance(source, dict) or set(source) != {'id', 'text'}
                or not isinstance(source['id'], str) or not 1 <= len(source['id']) <= 96
                or source['id'] in by_id or not isinstance(source['text'], str)):
            raise ValueError('invalid extraction source')
        by_id[source['id']] = source['text']
    eligible = [d for d in definitions if isinstance(d, dict) and d.get('value_type') == 'string']
    if not eligible:
        return {}
    fields = [{'field': d['field'], 'purpose': d['purpose'], 'allowed_values': d['allowed_values'],
               'accept_hypothesis': d['accept_hypothesis']}
              for d in eligible]
    raw = engine.profile_proposals(bank, sources, fields)
    if not isinstance(raw, list) or len(raw) > 16:
        raise ValueError('invalid extraction batch')
    grouped, direct, hypotheses = {}, [], []
    by_field = {d['field']: d for d in eligible}
    for proposal in raw:
        if (not isinstance(proposal, dict) or set(proposal) not in (
                {'source', 'field', 'value'}, {'source', 'field', 'value', 'kind', 'evidence'},
                {'source', 'field', 'value', 'kind', 'evidence', 'normalized'})
                or not isinstance(proposal['source'], str) or proposal['source'] not in by_id
                or not isinstance(proposal['value'], str) or not proposal['value']):
            raise ValueError('invalid extraction proposal')
        kind = proposal.get('kind', 'hypothesis')
        if kind not in ('hypothesis', 'stated_fact', 'stated_preference'):
            raise ValueError('invalid extraction kind')
        definition = by_field.get(proposal['field']) if isinstance(proposal['field'], str) else None
        if not definition:
            raise ValueError('unknown extraction field')
        text, value = by_id[proposal['source']], proposal['value']
        start = text.find(value)
        # Ambiguous occurrences cannot be used as independent evidence.
        if start < 0 or text.find(value, start + 1) >= 0:
            raise ValueError('ambiguous extraction span')
        if kind == 'hypothesis' and (definition['accept_hypothesis'] is not True
                                     or _UNSAFE_ATTRIBUTION.search(text) or _THIRD_PARTY.search(text)
                                     or _REPORTED_SPEECH.search(text)):
            continue
        item = {'field': proposal['field'], 'value': value, 'start': start, 'end': start + len(value)}
        if kind != 'hypothesis':
            evidence = proposal.get('evidence')
            if (not isinstance(evidence, str) or not evidence or evidence not in text or value not in evidence
                    or not _direct_allowed(text, kind, definition, value)):
                continue
            item['kind'] = kind
            if 'normalized' in proposal:
                item['normalized'] = proposal['normalized']
            direct.append((proposal, item))
        elif 'normalized' in proposal:
            raise ValueError('normalization requires a reviewed direct assertion')
        else:
            hypotheses.append((proposal, item))
        grouped.setdefault(proposal['source'], []).append(item)
    if direct:
        approved = engine.verify_profile_proposals(bank, sources, [proposal for proposal, _ in direct])
        if (not isinstance(approved, set) or any(type(i) is not int or not 0 <= i < len(direct) for i in approved)):
            raise ValueError('invalid verification result')
        for index, (proposal, item) in enumerate(direct):
            if index not in approved:
                grouped[proposal['source']].remove(item)
        grouped = {source: items for source, items in grouped.items() if items}
    if hypotheses:
        approved = engine.verify_profile_hypotheses(bank, sources, [proposal for proposal, _ in hypotheses])
        if (not isinstance(approved, set)
                or any(type(i) is not int or not 0 <= i < len(hypotheses) for i in approved)):
            raise ValueError('invalid hypothesis verification result')
        for index, (proposal, item) in enumerate(hypotheses):
            if index not in approved:
                grouped[proposal['source']].remove(item)
        grouped = {source: items for source, items in grouped.items() if items}
    for source_id, items in grouped.items():
        normalize_candidates(by_id[source_id], items, definitions)
    # Utterances with the same words in one captured window are not two
    # independent observations, even when a verifier approves both. Keep the
    # first source in the caller's pinned order, not the model's output order.
    # This does not infer independence of other paraphrases; source relations
    # across windows are checked by the durable extraction worker.
    seen_utterances = set()
    for source_id in by_id:
        retained = []
        for item in grouped.get(source_id, []):
            key = (utterance_words(by_id[source_id]), item['field'], item.get('kind', 'hypothesis'),
                   item.get('normalized', item['value']))
            if key not in seen_utterances:
                seen_utterances.add(key)
                retained.append(item)
        if retained:
            grouped[source_id] = retained
        else:
            grouped.pop(source_id, None)
    return grouped


def normalize_candidates(text, proposals, definitions):
    """Accept exact source spans and, when reviewed, dictionary enum values.

    Offsets are Python Unicode character offsets, not UTF-8 byte offsets. The
    proposer may not supply temporal claims or provenance. Normalization is
    restricted to direct assertions and an explicit dictionary value; its
    semantic equivalence, like any direct assertion, requires prior review.
    One bad proposal rejects the entire batch rather than publishing a subset.
    """
    if not isinstance(text, str) or not isinstance(proposals, list) or len(proposals) > 16:
        raise ValueError('invalid extraction batch')
    if not isinstance(definitions, list):
        raise ValueError('invalid dictionary')
    fields = {}
    for definition in definitions:
        if not isinstance(definition, dict) or not isinstance(definition.get('field'), str):
            raise ValueError('invalid dictionary')
        if definition['field'] in fields:
            raise ValueError('ambiguous dictionary')
        fields[definition['field']] = definition
    results, seen = [], set()
    for proposal in proposals:
        if not isinstance(proposal, dict) or set(proposal) not in (
                {'field', 'value', 'start', 'end'}, {'field', 'value', 'start', 'end', 'kind'},
                {'field', 'value', 'start', 'end', 'kind', 'normalized'}):
            raise ValueError('invalid proposal')
        field, value, start, end = (proposal[k] for k in ('field', 'value', 'start', 'end'))
        if (not isinstance(field, str) or not isinstance(value, str) or not value.strip()
                or len(value) > 4096 or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(text) or text[start:end] != value):
            raise ValueError('proposal is not an exact source span')
        definition = fields.get(field)
        kind = proposal.get('kind', 'hypothesis')
        canonical = proposal.get('normalized', value)
        if (not definition or definition.get('value_type') != 'string'
                or not isinstance(canonical, str) or not canonical.strip() or len(canonical) > 4096
                or 'normalized' in proposal and (kind == 'hypothesis' or not definition.get('allowed_values'))
                or kind == 'hypothesis' and (definition.get('accept_hypothesis') is not True
                                               or _UNSAFE_ATTRIBUTION.search(text) or _THIRD_PARTY.search(text)
                                               or _REPORTED_SPEECH.search(text))
                or kind != 'hypothesis' and not _direct_allowed(text, kind, definition, value)
                or not isinstance(definition.get('allowed_values'), list)
                or definition['allowed_values'] and canonical not in definition['allowed_values']):
            raise ValueError('proposal is not allowed by dictionary')
        fact = Fact.model_validate({'field': field, 'value': canonical, 'kind': kind}).model_dump(
            mode='json', by_alias=True, exclude_none=True)
        key = (field, canonical)
        if key in seen:
            raise ValueError('duplicate proposal')
        seen.add(key)
        results.append(fact)
    return results


def issue_candidates(connection, app, tenant, user, source_id, revision, proposals, definitions):
    """Re-read and lock the source when binding candidates to evidence.

    A caller must run this in its publication transaction. The source revision,
    authorship, current grants and write policy are checked again after the
    extractor's network call; no extracted text is trusted as a source.
    """
    config = connection.execute('SELECT config FROM applications WHERE app_id=%s FOR SHARE', (app,)).fetchone()
    connection.execute('''SELECT version FROM memory_subject_versions
      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', (app, tenant, user)).fetchone()
    source = _source(connection, app, tenant, user, source_id, revision)
    settings = config[0].get('profile_evidence') if config else None
    if (not isinstance(settings, dict) or settings.get('enabled') is not True
            or not _valid_source(source, user, revision) or not source[5]
            or source[11] != ''  # Never infer a real user profile from a scene.
            or source[10] == 'group' and settings.get('allow_group_source') is not True):
        raise ContactNotAuthorized()
    event = source[2]
    text = event['inline']['text'] if 'inline' in event else event['data']['text']
    facts = normalize_candidates(text, proposals, definitions)
    return [{'fact': fact, 'evidence': issue(connection, app, tenant, user, source_id, revision, fact, {})}
            for fact in facts]
