"""Resolve operator-registered pair policies without trusting request fields."""
from datetime import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from services.common.register import _id

MODES = {'standard': (True, True), 'read-previous': (True, False), 'off': (False, False)}


def resolve_policy(config, ref):
    if not isinstance(config,dict) or not isinstance(ref,str):
        raise ValueError('invalid policy')
    allowed=config.get('allowed_memory_policies',[config.get('memory_mode','off')])
    if not isinstance(allowed,list) or any(not isinstance(item,str) for item in allowed) or ref not in allowed:
        raise ValueError('policy not allowed')
    definitions=config.get('memory_policies',{})
    if not isinstance(definitions,dict):
        raise ValueError('invalid policy definitions')
    if ref in MODES:
        if ref in definitions:
            raise ValueError('built-in policy cannot be overwritten')
        return {'mode':ref,'read':MODES[ref][0],'write':MODES[ref][1], 'reminders':None}
    _id(ref,'policy_ref')
    definition=definitions.get(ref)
    if (not isinstance(definition,dict) or set(definition) != {'mode','reminders'}
            or not isinstance(definition['mode'],str) or definition['mode'] not in MODES):
        raise ValueError('invalid policy definition')
    reminders=definition['reminders']
    if (not isinstance(reminders,dict) or set(reminders)!={'create','dispatch','channels','quiet_hours'}
            or type(reminders['create']) is not bool or type(reminders['dispatch']) is not bool
            or not isinstance(reminders['channels'],list) or not reminders['channels']):
        raise ValueError('invalid reminder policy')
    for channel in reminders['channels']:
        _id(channel,'channel')
    if len(set(reminders['channels'])) != len(reminders['channels']):
        raise ValueError('duplicate channel')
    quiet=reminders['quiet_hours']
    if not isinstance(quiet,dict) or set(quiet)!={'zone','start','end'}:
        raise ValueError('invalid quiet hours')
    try:
        if not isinstance(quiet['zone'],str):
            raise ValueError('invalid zone')
        ZoneInfo(quiet['zone'])
        start,end=(time.fromisoformat(quiet[name]) for name in ('start','end'))
        if start.tzinfo or end.tzinfo or start==end:
            raise ValueError('invalid quiet hours')
    except (TypeError,ValueError,ZoneInfoNotFoundError):
        raise ValueError('invalid quiet hours') from None
    read,write=MODES[definition['mode']]
    return {'mode':definition['mode'],'read':read,'write':write,'reminders':reminders}
