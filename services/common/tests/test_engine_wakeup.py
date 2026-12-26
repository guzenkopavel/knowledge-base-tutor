import asyncio
import json
import os
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from psycopg import sql
import sys
import threading
import time
from types import SimpleNamespace

import psycopg

from services.memory import engine_wakeup as w
from services.common import python_app as app_module


def test_only_empty_payload_and_failure_is_best_effort():
    calls = []
    class DB:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, query, args): calls.append((query,args))
    assert w._send(DB, w.CHANNEL)
    assert calls == [('SELECT pg_notify(%s, %s)', (w.CHANNEL,''))]
    def failed(): raise psycopg.OperationalError('synthetic')
    assert not w._send(failed, w.CHANNEL)


def test_only_newly_accepted_appends_nudge():
    calls = []
    sender = SimpleNamespace(nudge=lambda: calls.append(True))
    w.after_append(sender, {'applied':'already_present'})
    w.after_append(sender, {})
    w.after_append(None, {'applied':'accepted'})
    w.after_append(sender, {'applied':'accepted','source':{'id':'sensitive'}})
    assert calls == [True]


def test_busy_sender_coalesces_and_stops(monkeypatch):
    entered, release, second = threading.Event(),threading.Event(),threading.Event()
    calls = []
    def send(factory, channel):
        calls.append(channel)
        if len(calls) == 1:
            entered.set(); release.wait(2)
        else: second.set()
    monkeypatch.setattr(w,'_send',send)
    sender = w.Sender(lambda: None)
    try:
        sender.nudge(); assert entered.wait(1)
        start = time.monotonic()
        for _ in range(1000): sender.nudge()
        assert time.monotonic()-start < .2
        release.set(); assert second.wait(1)
        assert len(calls) == 2
    finally:
        release.set(); sender.close()
    assert not sender.thread.is_alive()
    sender.nudge()
    assert not sender.pending.is_set()


def environment(monkeypatch):
    monkeypatch.setenv('COMPANION_SERVICE','memory')
    monkeypatch.setenv('MEMORY_ENGINE_WAKEUP','1')
    monkeypatch.setenv('MEMORY_READ_POOL_SIZE','0')
    monkeypatch.setenv('MEMORY_COURSE_POOL_SIZE','0')


def test_apps_have_independent_senders_and_lifespans(monkeypatch):
    environment(monkeypatch)
    seen, first, second = [],threading.Event(),threading.Event()
    class DB:
        def __init__(self, dsn): self.dsn = dsn
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def execute(self, query, args):
            assert args == (w.CHANNEL,'')
            seen.append(self.dsn)
            (first if self.dsn == 'app-one' else second).set()
    monkeypatch.setattr(psycopg,'connect',lambda dsn,**kw: DB(dsn))
    monkeypatch.setenv('DATABASE_URL','app-one'); a = app_module.create_app()
    monkeypatch.setenv('DATABASE_URL','app-two'); b = app_module.create_app()
    async def run():
        async with a.router.lifespan_context(a), b.router.lifespan_context(b):
            sa,sb = a.state.memory_wakeup,b.state.memory_wakeup
            assert sa is not sb
            w.after_append(sa,{'applied':'accepted'}); assert first.wait(1)
            assert seen == ['app-one']
            w.after_append(sb,{'applied':'accepted'}); assert second.wait(1)
        assert a.state.memory_wakeup is None and b.state.memory_wakeup is None
        assert not sa.thread.is_alive() and not sb.thread.is_alive()
    asyncio.run(run())
    assert seen == ['app-one','app-two']


def test_startup_failure_and_disabled_are_safe(monkeypatch):
    environment(monkeypatch)
    def fail(*args): raise RuntimeError('synthetic thread failure')
    monkeypatch.setattr(w,'Sender',fail)
    a = app_module.create_app()
    async def run():
        async with a.router.lifespan_context(a):
            assert a.state.memory_wakeup is None
    asyncio.run(run())
    monkeypatch.delenv('MEMORY_ENGINE_WAKEUP')
    b = app_module.create_app()
    async def disabled():
        async with b.router.lifespan_context(b):
            assert b.state.memory_wakeup is None
    asyncio.run(disabled())


def test_sender_lifecycle_with_pools(monkeypatch):
    environment(monkeypatch)
    monkeypatch.setenv('MEMORY_READ_POOL_SIZE','1')
    monkeypatch.setenv('MEMORY_COURSE_POOL_SIZE','1')
    closed = []
    class Pool:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): closed.append(self)
        def connection(self): pass
    monkeypatch.setitem(sys.modules,'psycopg_pool',SimpleNamespace(ConnectionPool=Pool))
    app = app_module.create_app()
    async def run():
        async with app.router.lifespan_context(app):
            sender = app.state.memory_wakeup
            assert sender is not None and sender.thread.is_alive()
            assert app.state.address_connect and app.state.course_turn_connect
        assert app.state.memory_wakeup is None and not sender.thread.is_alive()
    asyncio.run(run())
    assert len(closed) == 2


def test_append_reports_new_write_but_not_replay_or_existing(monkeypatch):
    from services.memory import events as ev, story_inputs
    from contextlib import nullcontext
    identity = SimpleNamespace(app_id='a',principal='p',config_revision=1)
    body = {'write_ref':'w','policy_epoch':1,'branch_rev':1,'event':{
        'meta':{'source_id':'s','source_rev':1,'event_id':'e','turn_id':'t','role':'user',
                'speaker':'u','origin':'conversation','modality':'text','at':'2026-01-01T00:00:00Z'},
        'data':{'kind':'message','stage':'final_input','text':'synthetic'}}}
    monkeypatch.setattr(ev,'lock_current_identity',lambda *_: None)
    monkeypatch.setattr(ev,'lock_authorized_session',lambda *_: ('t','u','p',1,0,'','main','web','private'))
    monkeypatch.setattr(ev,'_turn_action',lambda *_: None)
    monkeypatch.setattr(story_inputs,'enqueue',lambda *_: None)
    class DB:
        def __init__(self, mode): self.mode=mode; self.writes=[]
        def transaction(self): return nullcontext()
        def execute(self, query, params=()):
            q=' '.join(query.split()); row=None
            if 'SELECT write_enabled,policy_epoch,write_ref' in q: row=(True,1,'w')
            elif 'SELECT 1 FROM memory_speaker_grants' in q: row=(1,)
            elif 'SELECT version FROM memory_subject_versions' in q: row=(1,)
            elif 'SELECT body_hash,response FROM memory_intentions' in q and self.mode=='replay':
                row=(ev._digest(body),{'applied':'accepted','source':{'id':'src','rev':1}})
            elif 'SELECT service_id,session_id,seq,turn_id,current_rev,revoked_at,source_kind' in q and self.mode=='existing':
                row=('src','session',1,'t',1,None,'event')
            elif 'SELECT event_hash FROM memory_event_revisions' in q and self.mode=='existing': row=(ev._digest(body['event']),)
            elif 'UPDATE memory_subject_versions SET version=version+1' in q: row=(2,)
            if q.startswith('INSERT INTO memory_outbox'): self.writes.append(q)
            return SimpleNamespace(fetchone=lambda: row)
    for mode, changed, applied, outbox in [('new',True,'accepted',1),('replay',False,'accepted',0),
                                           ('existing',False,'already_present',0)]:
        db=DB(mode)
        receipt, actual = ev.append_event(db,identity,'session',body,'key',with_change=True)
        assert (actual,receipt['applied'],len(db.writes)) == (changed,applied,outbox)
        assert isinstance(ev.append_event(DB(mode),identity,'session',body,'key'),dict)


@pytest.mark.skipif(os.getenv('MEMORY_WAKEUP_TEST_ISOLATED') != '1',
                    reason='requires explicitly isolated PostgreSQL')
def test_postgres_wakeup_queue_and_two_phase_commit():
    from services.memory.engine_worker import run_once, OutboxPoll
    dsn = os.environ.get('MEMORY_WAKEUP_TEST_DSN', '')
    url = urlsplit(dsn)
    # No query options, external hosts, production roles or databases.
    if (url.scheme, url.hostname, url.port, url.path, url.username) != (
            'postgresql', '127.0.0.1', 19869, '/companion_courses', 'companion_courses') or url.query or url.fragment:
        pytest.fail('isolated PostgreSQL DSN required')
    # Override libpq environment defaults such as PGHOSTADDR.
    dsn = psycopg.conninfo.make_conninfo(dsn, hostaddr='127.0.0.1', connect_timeout=3)
    schema = 'wakeup_' + uuid4().hex
    channel = 'wakeup_' + uuid4().hex
    prepared = 'wakeup_' + uuid4().hex
    def connect():
        db = psycopg.connect(dsn, autocommit=True, connect_timeout=3)
        try:
            db.execute(sql.SQL('SET search_path TO {}, pg_catalog').format(sql.Identifier(schema)))
            if db.execute('SELECT current_schema()').fetchone()[0] != schema:
                raise RuntimeError('isolated schema unavailable')
            return db
        except BaseException:
            db.close()
            raise
    admin = psycopg.connect(dsn, autocommit=True, connect_timeout=3)
    listener = sender = None
    created = False
    try:
        row = admin.execute('SELECT current_database(),current_user,inet_server_port()').fetchone()
        # A loopback-forwarded PostgreSQL may listen on its internal 5432.
        if row[:2] != ('companion_courses','companion_courses') or row[2] not in (19869, 5432):
            pytest.fail('isolated PostgreSQL identity mismatch')
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        created = True
        with connect() as db:
            db.execute(DDL, prepare=False)
        listener = w.Listener(dsn, channel)
        sender = w.Sender(connect, channel)
        assert listener.wait(0)
        with connect() as db:
            db.execute('BEGIN')
            db.execute("INSERT INTO memory_outbox VALUES('prepared','a','t','u','p','other','{}',clock_timestamp())")
            db.execute(sql.SQL('PREPARE TRANSACTION {}').format(sql.Literal(prepared)))
            assert db.execute("SELECT count(*) FROM memory_outbox WHERE outbox_id='prepared'").fetchone()[0] == 0
            db.execute(sql.SQL('COMMIT PREPARED {}').format(sql.Literal(prepared)))
            sender.nudge()
            assert listener.wait(2)
            db.execute('BEGIN')
            db.execute('SELECT pg_notify(%s,%s)',(channel,''))
            try:
                with pytest.raises(psycopg.errors.FeatureNotSupported):
                    db.execute(sql.SQL('PREPARE TRANSACTION {}').format(sql.Literal(prepared)))
            finally:
                db.execute('ROLLBACK')
            seed(db,0,permitted=False)
            seed(db,1)
            calls = []
            engine = SimpleNamespace(submit=lambda *args: calls.append(args))
            poll = OutboxPoll()
            assert run_once(db,engine,poll=poll)  # Revoked source is skipped.
            assert run_once(db,engine,poll=poll)  # Authorized source reaches submit.
            assert len(calls) == 1
            assert db.execute("SELECT status FROM memory_engine_jobs WHERE source_id='source0'").fetchone() == ('skipped',)
            assert db.execute("SELECT status FROM memory_engine_jobs WHERE source_id='source1'").fetchone() == ('polling',)
        with connect() as db:
            db.execute('SELECT pg_notify(%s,%s)',('other_' + uuid4().hex,'synthetic'))
        assert not listener.wait(.03)
        listener.db.close()
        assert not listener.wait(.01)
        assert listener.wait(0)  # Reconnect requests a rescan.
    finally:
        if sender is not None: sender.close()
        if listener is not None: listener.close()
        try:
            if created:
                if admin.execute('SELECT 1 FROM pg_prepared_xacts WHERE gid=%s',(prepared,)).fetchone():
                    admin.execute(sql.SQL('ROLLBACK PREPARED {}').format(sql.Literal(prepared)))
                admin.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
        finally:
            admin.close()


DDL = """
CREATE TABLE applications(app_id text PRIMARY KEY,config jsonb NOT NULL);
CREATE TABLE memory_outbox(outbox_id text PRIMARY KEY,app_id text,tenant_id text,user_id text,persona_id text,
 kind text,payload jsonb,created_at timestamptz DEFAULT clock_timestamp());
CREATE TABLE memory_event_sources(service_id text PRIMARY KEY,app_id text,tenant_id text,user_id text,persona_id text,
 principal text,scene_key text,branch text,source_id text,session_id text,current_rev int,revoked_at timestamptz,source_kind text);
CREATE TABLE memory_event_revisions(app_id text,tenant_id text,user_id text,persona_id text,principal text,
 scene_key text,branch text,source_id text,source_rev int,event jsonb);
CREATE TABLE memory_sessions(session_id text,channel text,audience text);
CREATE TABLE memory_pair_policies(app_id text,tenant_id text,user_id text,persona_id text,write_enabled bool,policy_epoch int);
CREATE TABLE memory_source_redactions(source_id text);
CREATE TABLE memory_record_basis(record_id text,source_id text,source_rev int,record_rev int);
CREATE TABLE memory_records(record_id text,current_rev int,revoked_at timestamptz);
CREATE TABLE memory_scope_grants(app_id text,tenant_id text,user_id text,persona_id text,channel text,audience text,
 scene_key text,branch text,principal text,grant_generation uuid);
CREATE TABLE memory_speaker_grants(app_id text,tenant_id text,user_id text,persona_id text,channel text,audience text,
 scene_key text,branch text,principal text,speaker text,role text,grant_generation uuid);
CREATE TABLE memory_engine_outbox_seen(outbox_id text PRIMARY KEY);
CREATE TABLE memory_engine_jobs(job_id uuid PRIMARY KEY,outbox_id text,app_id text,tenant_id text,user_id text,persona_id text,
 source_id text,source_rev int,bank_id text,document_id text,operation_id uuid,status text DEFAULT 'ready',policy_epoch int,
 scope_grant_generation uuid,speaker_grant_generation uuid,lease_id uuid,lease_until timestamptz,
 next_attempt timestamptz DEFAULT clock_timestamp(),attempts int DEFAULT 0,created_at timestamptz DEFAULT clock_timestamp(),
 updated_at timestamptz DEFAULT clock_timestamp(),UNIQUE(source_id,source_rev));
CREATE TABLE memory_engine_windows(window_id text,app_id text);
CREATE TABLE memory_engine_window_runs(window_id text,status text);
CREATE TABLE memory_profile_extraction_jobs(window_id text,status text);
INSERT INTO applications VALUES('a','{"max_jobs":999}');
INSERT INTO memory_pair_policies VALUES('a','t','u','p',true,1);
INSERT INTO memory_sessions VALUES('session','web','private');
"""


def seed(db, i, permitted=True):
    src = 'source'+str(i)
    with db.transaction():
        db.execute("INSERT INTO memory_event_sources VALUES(%s,'a','t','u','p','principal','','main',%s,'session',1,NULL,'event')", (src,src))
        db.execute("INSERT INTO memory_event_revisions VALUES('a','t','u','p','principal','','main',%s,1,%s::jsonb)",
            (src,json.dumps({'meta':{'speaker':'u','role':'user'},'data':{'kind':'message','stage':'final_input','text':'synthetic'}})))
        db.execute("INSERT INTO memory_outbox VALUES(%s,'a','t','u','p','source.created',%s::jsonb,clock_timestamp())",
            ('out'+str(i),json.dumps({'source_id':src,'rev':1})))
        if i == 0:
            db.execute("INSERT INTO memory_scope_grants VALUES('a','t','u','p','web','private','','main','principal',%s)",(uuid4(),))
            db.execute("INSERT INTO memory_speaker_grants VALUES('a','t','u','p','web','private','','main','principal','u','user',%s)",(uuid4(),))
        if not permitted:
            db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',(src,))
    return src
