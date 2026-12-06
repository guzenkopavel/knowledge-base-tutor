"""Stateless control extraction with the pinned native Memobase stages.

The returned summaries are untrusted hints, not profile facts or evidence.
Each source is processed separately so the caller can bind any subsequently
verified literal span to exactly one original revision. No Memobase profile is
written and this module does not authorize or publish a proposal.
"""
from datetime import datetime


async def extract_hints(sources):
    if not isinstance(sources,list) or not 1<=len(sources)<=32:
        raise ValueError('invalid sources')
    seen=set()
    validated=[]
    for source in sources:
        if (not isinstance(source,dict) or set(source)!={'id','text','at'}
                or not isinstance(source['id'],str) or not 1<=len(source['id'])<=96
                or source['id'] in seen or not isinstance(source['text'],str)
                or not 1<=len(source['text'])<=16000 or not isinstance(source['at'],str)):
            raise ValueError('invalid source')
        try:
            timestamp=datetime.fromisoformat(source['at'].replace('Z','+00:00'))
        except ValueError:
            raise ValueError('invalid source time') from None
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError('source time must have a timezone')
        seen.add(source['id'])
        validated.append((source,timestamp))
    from memobase_server.controllers.modal.chat.entry_summary import entry_chat_summary
    from memobase_server.controllers.modal.chat.extract import extract_topics
    from memobase_server.env import ProfileConfig
    from memobase_server.models.blob import ChatBlob, OpenAICompatibleMessage
    from memobase_server.models.response import UserProfilesData

    result=[]
    for source,timestamp in validated:
        message=OpenAICompatibleMessage(role='user',alias='user',content=source['text'],created_at=source['at'])
        blob=ChatBlob(created_at=timestamp,messages=[message])
        config,empty=ProfileConfig(),UserProfilesData(profiles=[])
        summary=await entry_chat_summary('control','control',[blob],config,empty)
        if not summary.ok() or not isinstance(summary.data(),str) or len(summary.data())>50000:
            raise ValueError('invalid Memobase summary')
        extracted=await extract_topics('control','control',summary.data(),config,empty)
        if not extracted.ok() or not isinstance(extracted.data(),dict):
            raise ValueError('invalid Memobase extraction')
        data=extracted.data()
        contents,attributes=data.get('fact_contents'),data.get('fact_attributes')
        if (not isinstance(contents,list) or not isinstance(attributes,list)
                or len(contents)!=len(attributes) or len(contents)>16):
            raise ValueError('invalid Memobase extraction')
        for memo,attribute in zip(contents,attributes,strict=True):
            if (not isinstance(memo,str) or not 1<=len(memo)<=4096
                    or not isinstance(attribute,dict) or set(attribute)!={'topic','sub_topic'}
                    or any(not isinstance(value,str) or not 1<=len(value)<=256 for value in attribute.values())):
                raise ValueError('invalid Memobase hint')
            result.append({'source':source['id'],'memo':memo,**attribute})
    return result


def normalize_hints(engine, bank, sources, definitions, hints):
    """Map control hints to source spans through the normal evidence admission.

    The caller must still pin/recheck the complete window, issue evidence and
    use the owner CAS. An extractor hint alone never reaches User Profile.
    """
    from services.memory.profile_extraction import extract_candidates

    if not isinstance(hints,list):
        raise ValueError('invalid hints')

    class ControlAdapter:
        def profile_proposals(self, bank, sources, fields):
            proposals=engine.profile_proposals(bank,sources,fields,hints=hints)
            if not isinstance(proposals,list) or len(proposals)>16:
                raise ValueError('invalid control proposals')
            if any(not isinstance(item,dict) or item.get('source') not in
                   {hint.get('source') for hint in hints if isinstance(hint,dict)} for item in proposals):
                raise ValueError('control proposal lacks source hint')
            if not proposals:
                return []
            approved=engine.verify_profile_hint_alignment(bank,sources,proposals,hints)
            if (not isinstance(approved,set) or any(type(index) is not int or not 0<=index<len(proposals)
                                                    for index in approved)):
                raise ValueError('invalid control review')
            return [item for index,item in enumerate(proposals) if index in approved]

        def verify_profile_proposals(self,*args):
            return engine.verify_profile_proposals(*args)

        def verify_profile_hypotheses(self,*args):
            return engine.verify_profile_hypotheses(*args)

    return extract_candidates(ControlAdapter(),bank,sources,definitions)
