import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUp, AudioLines, Download, MessageSquare, Mic, MicOff, PhoneOff, RotateCw, SlidersHorizontal, X } from 'lucide-react';
import {useMicrophonePermission} from './use-microphone-permission';
import { LastReply } from './last-reply';
import { CallSession } from './call-session';
import { VoiceField } from './VoiceField';
import { MAX_UTTERANCE_CHARS, answerModelLabel, clientEventSchema, providerStatusFromHealth, personaCatalogSchema, type MemoryEditAction, type PersonaCatalog, type CallState, type ServerEvent } from '@voice/voice-protocol';

type TranscriptEntry = {
  deliveryId?:string;
  turnId?:number;
  speaker?: string;
  answerModel?: string;
  id: string;
  role: 'user' | 'assistant';
  text: string;
  time: string;
  saved?:boolean;
};
type MemoryEditor=Readonly<{turnId:number;kind:MemoryEditAction['kind'];text:string}>;

type Metric = {
  name: string;
  value: number;
  turnId?: number;
};

type ProviderStatus = {
  stt: boolean;
  tts: boolean;
  llm: boolean;
};

const stateLabels: Record<CallState, string> = {
  idle: 'Ожидание',
  connecting: 'Соединяю',
  listening: 'Слушаю',
  processing: 'Готовлю ответ',
  speaking: 'Отвечаю',
  ended: 'Разговор завершён',
  error: 'Ошибка соединения',
};

const microphoneLabels = {
  unknown: 'Микрофон не проверен',
  prompt: 'Микрофон ещё не разрешён',
  granted: 'Микрофон доступен',
  denied: 'Доступ к микрофону запрещён',
  requesting: 'Ожидаю разрешения браузера',
  missing: 'Микрофон не найден',
  busy: 'Микрофон занят',
  unavailable: 'Микрофон недоступен',
  insecure: 'Для микрофона откройте localhost или HTTPS',
};

const metricLabels: Record<string, string> = {
  reply_ready_ms: 'Подготовка ответа',
  llm_first_token_ms: 'Первый текст модели',
  tts_first_audio_ms: 'Первое аудио',
};

function nowTime() {
  return new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(new Date());
}

function App() {
  const microphone=useMicrophonePermission();
  const sessionRef = useRef<CallSession | null>(null);
  const listenerFeedback = useRef(false);
  const startedAtRef = useRef<number | null>(null);
  const lastMicrophoneUpdate = useRef(0);
  const inspectorRef = useRef<HTMLDialogElement>(null);
  const textRef = useRef<HTMLInputElement>(null);
  const [state, setState] = useState<CallState>('idle');
  const [instructions, setInstructions] = useState('');
  const [catalog, setCatalog] = useState<PersonaCatalog | null | undefined>();
  const [personaId, setPersonaId] = useState('');
  const currentChoice = useRef<{ projectId: string; id: string } | null>(null);
  const persona = catalog?.personas.find(item => item.id === personaId);
  const [voiceReady,setVoiceReady]=useState(false);
  const [muted, setMuted] = useState(false);
  const [inputReady,setInputReady]=useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [composerOpen, setComposerOpen] = useState(false);
  const [serviceConnected, setServiceConnected] = useState<boolean | null>(null);
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [metrics, setMetrics] = useState<Metric[]>([]);
  const [conversation,setConversation]=useState<'normal'|'candidate'|'waiting'>('normal');
  const [voiceEngine,setVoiceEngine]=useState('Не проверено');
  const [recoveries,setRecoveries]=useState(0);
  const [providers, setProviders] = useState<ProviderStatus>({ stt: false, tts: false, llm: false });
  const [text, setText] = useState('');
  const [duration, setDuration] = useState(0);
  const [error, setError] = useState('');
  const [memoryStatus,setMemoryStatus]=useState<Extract<ServerEvent,{type:'memory_status'}>['status']>();
  const [memoryWriteFailed,setMemoryWriteFailed]=useState(false);
  const [memoryEditor,setMemoryEditor]=useState<MemoryEditor>();
  const [memoryEditStatus,setMemoryEditStatus]=useState('');
  const pendingEdit=useRef<{turnId:number;callId:string;action:MemoryEditAction}|undefined>(undefined);
  const [mode, setMode] = useState<'voice'|'text'>('voice');
  const [microphoneLevel, setMicrophoneLevel] = useState(0);
  const [recognizing, setRecognizing] = useState('');
  const [journalUrl,setJournalUrl]=useState<string>();
  const [reply] = useState(()=>new LastReply());
  const [replaying,setReplaying] = useState(false);
  const [replayError,setReplayError] = useState(false);
  const [hasReply,setHasReply] = useState(false);
  const clearReply = useCallback(()=>{
    reply.discard();
    setHasReply(false);setReplaying(false);setReplayError(false);
  },[reply]);
  const clearPrivateConversation=useCallback(()=>{
    clearReply();setTranscript([]);setRecognizing('');setJournalUrl(undefined);setMetrics([]);setText('');
    setMemoryStatus(undefined);setMemoryWriteFailed(false);
    setMemoryEditor(undefined);setMemoryEditStatus('');pendingEdit.current=undefined;
  },[clearReply]);
  const [problemMarks,setProblemMarks]=useState(0);
  const [speakerSupported,setSpeakerSupported]=useState(false);
  const [speakerPilot,setSpeakerPilot]=useState(false);
  const [speakerState,setSpeakerState]=useState<Extract<ServerEvent,{type:'speaker_state'}>>();
  const [speakerTurn,setSpeakerTurn]=useState<Extract<ServerEvent,{type:'speaker_turn'}>>();

  const pushTranscript = useCallback(({role, text, speaker, answerModel, turnId, deliveryId}: Extract<ServerEvent, {type: 'transcript'}>) => {
    if (!text.trim()) return;
    setTranscript(current => [...current, { id: crypto.randomUUID(), role, text, speaker, answerModel, turnId, deliveryId, time: nowTime() }]);
  }, []);

  useEffect(()=>{
    const entry=transcript.at(-1),session=sessionRef.current;
    if(!session||entry?.role!=='assistant'||!entry.deliveryId||entry.turnId===undefined)return;
    const {turnId,deliveryId}=entry;
    let frame=requestAnimationFrame(()=>{
      frame=requestAnimationFrame(()=>{
        const message=document.getElementById(entry.id);
        if(document.visibilityState==='visible'&&session===sessionRef.current&&message?.isConnected&&
          message.getClientRects().length&&message.textContent===entry.text)session.shown(turnId,deliveryId);
      });
    });
    return ()=>cancelAnimationFrame(frame);
  },[transcript]);

  const handleEvent = useCallback((event: ServerEvent) => {
    if(event.type==='speaker_state')setSpeakerState(event);
    if(event.type==='speaker_turn')setSpeakerTurn(event);
    if(event.type==='conversation')setConversation(event.status);
    if(event.type==='playback_control'&&event.action==='resume')setRecoveries(n=>n+1);
    if(event.type==='call_info')setJournalUrl(`/api/diagnostics/${event.callId}`);
    if(event.type==='memory_status')setMemoryStatus(event.status);
    if(event.type==='memory_write'){
      if(event.kind==='input'&&event.status==='complete')
        setTranscript(current=>current.map(entry=>entry.role==='user'&&entry.turnId===event.turnId?{...entry,saved:true}:entry));
      if(event.status==='failed'||event.status==='incomplete')setMemoryWriteFailed(true);
    }
    if(event.type==='memory_edit_result'){
      const request=pendingEdit.current;
      if(request?.callId===event.callId&&request.turnId===event.turnId){
        pendingEdit.current=undefined;
        if(event.status==='complete'){
          const action=request.action;
          setTranscript(current=>current.flatMap(entry=>entry.turnId!==event.turnId?[entry]:
            entry.role==='user'&&action.kind==='replace'?[{...entry,text:action.text}]:[]));
          clearReply();setMemoryEditor(undefined);
          setMemoryEditStatus(action.kind==='forget'?'Реплика удалена из личной памяти.':'Реплика исправлена в личной памяти.');
        }else setMemoryEditStatus(event.status==='unconfirmed'?'Изменение не подтверждено. Повторите ту же операцию.':
          'Для этой реплики изменение памяти недоступно.');
      }
    }
    if (event.type === 'state') {if(event.inputReady||event.state==='speaking'||event.state==='listening')setInputReady(true);setState(event.state);if(event.state==='connecting'||event.state==='ended')setConversation('normal');}
    if (event.type === 'transcript' && event.final) pushTranscript(event);
    if (event.type === 'transcript' && event.role === 'user') setRecognizing(event.final ? '' : event.text);
    if (event.type === 'metric') {
      setMetrics(current => {
        const next = current.filter(metric => metric.name !== event.name || metric.turnId !== event.turnId);
        return [...next, { name: event.name, value: event.value, turnId: event.turnId }];
      });
    }
    if (event.type === 'error') {
      setError(event.message);
      setState('error');
    }
    if (event.type === 'ended') {
      setState('ended');
      setMuted(false);
    }
  }, [pushTranscript,clearReply]);

  const refreshHealth = useCallback(async () => {
    try {
      const [response, list] = await Promise.all([
        fetch('/api/health', { cache: 'no-store' }),
        fetch('/api/personas', { cache: 'no-store' }),
      ]);
      if (list.status === 404) {
        if (currentChoice.current) setInstructions('');
        currentChoice.current = null;
        document.title = 'Голос';
        setCatalog(null); // Older APIs accept instructions directly.
        setPersonaId('');
      } else {
        if (!list.ok) throw new Error('catalog failed');
        const next = personaCatalogSchema.parse(await list.json());
        let saved: string | null = null;
        if(next.protectedModeV1!==1)try { saved = localStorage.getItem('voice.persona.' + next.projectId); } catch { /* Optional preference. */ }
        const previous = currentChoice.current;
        const preferred = previous?.projectId === next.projectId ? previous.id : saved;
        const id = next.personas.find(item => item.id === preferred)?.id ?? next.defaultPersonaId;
        if (previous?.projectId !== next.projectId || previous.id !== id) setInstructions('');
        currentChoice.current = { projectId: next.projectId, id };
        setPersonaId(id);
        document.title = next.name;
        setCatalog(next);
      }
      if (!response.ok) throw new Error('health failed');
      const value = await response.json();
      setServiceConnected(true);
      listenerFeedback.current=value.capabilities?.listenerFeedback===true;
      setSpeakerSupported(value.capabilities?.speakerRoutingV1===true);
      setProviders(providerStatusFromHealth(value));
      setVoiceReady(value.voice?.ready === true);
      setVoiceEngine(value.voice?.engine==='pipecat'?`Pipecat 1.10.0 · ${value.voice.model??'Smart Turn'} · ${value.voice.ready?'готов':'недоступен'}`:'Legacy STT');
    } catch {
      setCatalog(undefined);
      setServiceConnected(false);
      setVoiceReady(false);
      setVoiceEngine('Недоступен');
      setProviders({ stt: false, tts: false, llm: false });
    }
  }, []);

  useEffect(() => { void refreshHealth(); }, [refreshHealth]);

  useEffect(() => {
    const dialog = inspectorRef.current;
    if (inspectorOpen && !dialog?.open) dialog?.showModal();
    if (!inspectorOpen && dialog?.open) dialog.close();
  }, [inspectorOpen]);

  useEffect(() => {
    if (!['connecting', 'listening', 'processing', 'speaking'].includes(state)) return;
    const timer = window.setInterval(() => {
      if (startedAtRef.current) setDuration(Math.floor((Date.now() - startedAtRef.current) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [state]);

  useEffect(() => () => { reply.discard();void sessionRef.current?.end();sessionRef.current=null; }, [reply]);

  const choosePersona = (id: string) => {
    if (!catalog) return;
    currentChoice.current = { projectId: catalog.projectId, id };
    setPersonaId(id);
    setInstructions('');
    if(catalog.protectedModeV1!==1)try { localStorage.setItem('voice.persona.' + catalog.projectId, id); } catch { /* Keep the choice in this tab. */ }
  };
  const ttsReady = persona && persona.id !== catalog?.defaultPersonaId ? persona.ttsConfigured : providers.tts;

  const startCall = useCallback(async (callMode: 'voice'|'text' = 'voice') => {
    if (catalog === undefined) return;
    const required=document.querySelector<HTMLMetaElement>('meta[name="voice-protected-required"]')?.content==='1';
    if(required&&catalog?.protectedModeV1!==1){setError('Защищённое подключение недоступно.');return;}
    const protectedMode=required||catalog?.protectedModeV1===1;
    await sessionRef.current?.end();
    clearReply();reply.reset();
    setMode(callMode); setMuted(false); setRecognizing(''); setMicrophoneLevel(0);
    setJournalUrl(undefined);setProblemMarks(0);
    setSpeakerState(undefined);setSpeakerTurn(undefined);
    if (callMode==='voice' && (!voiceReady || !ttsReady || !providers.stt)) {
      setError('Голосовой режим недоступен. Проверьте речевой движок, распознавание и синтез в настройках.');
      setInspectorOpen(true);
      return;
    }
    setError('');
    setMemoryStatus(undefined);setMemoryWriteFailed(false);
    setMemoryEditor(undefined);setMemoryEditStatus('');pendingEdit.current=undefined;
    setText('');
    setComposerOpen(callMode === 'text');
    setInputReady(false);setState('connecting');
    setTranscript([]);
    setMetrics([]); setRecoveries(0);
    setDuration(0);
    startedAtRef.current = Date.now();
    const session = new CallSession({
      onReplyPcm: (segment,samples)=>{
        if(sessionRef.current!==session)return;
        const available=reply.available;
        reply.accept(segment,samples);
        if(available!==reply.available)setHasReply(reply.available);
      },
      onEvent: event=>{
        if(sessionRef.current!==session)return;
        if(event.type==='audio_end')reply.finish(event.turnId);
        handleEvent(event);
        if(protectedMode&&event.type==='ended'){
          clearPrivateConversation();sessionRef.current=null;microphone.cancel();
          if(event.reason==='access_revoked'){setError('Доступ к разговору отозван.');window.dispatchEvent(new Event('voice:access-lost'));}
        }
      },
      onMicrophoneFrame: pcm => {
        if (performance.now() - lastMicrophoneUpdate.current < 200) return;
        lastMicrophoneUpdate.current = performance.now();
        let energy=0; for(const sample of pcm) energy+=(sample/32768)**2;
        setMicrophoneLevel(Math.sqrt(energy/pcm.length));
      },
      onConnectionClosed: () => {
        if (sessionRef.current === session) {
          if(protectedMode){clearPrivateConversation();sessionRef.current=null;microphone.cancel();}
          setState(current => current === 'ended' ? current : 'error');
          setError('Соединение с голосовым сервисом прервалось.');
        }
      },
    });
    sessionRef.current = session;
    try {
      if(callMode==='voice')microphone.starting();
      const character = protectedMode?'':instructions.trim();
      await session.start(callMode, character || undefined, persona?.id, listenerFeedback.current,speakerSupported&&speakerPilot,protectedMode);
      if(callMode==='voice'&&sessionRef.current===session&&session.active)microphone.granted();
    } catch (cause) {
      if(sessionRef.current!==session)return;
      if(callMode==='voice'){microphone.failed(cause);setError('Не удалось начать голосовой звонок. Проверьте статус микрофона ниже.');}
      else setError(cause instanceof Error ? cause.message : 'Не удалось начать звонок.');
      setState('error');
      await session.end();
    }
  }, [reply, clearReply, clearPrivateConversation, handleEvent, instructions, providers.stt, microphone, voiceReady, ttsReady, catalog, persona,speakerSupported,speakerPilot]);

  const endCall = useCallback(async () => {
    await sessionRef.current?.end();
    sessionRef.current = null;
    microphone.cancel();
    if(catalog?.protectedModeV1===1)clearPrivateConversation();
    setState('ended');
  }, [microphone.cancel,catalog,clearPrivateConversation]);

  const toggleMute = useCallback(async () => {
    const next = !muted;
    setMuted(next);
    sessionRef.current?.setMuted(next);
  }, [muted]);

  const sendText = useCallback(() => {
    const parsed = clientEventSchema.safeParse({ type: 'text', text });
    if (!parsed.success) return;
    setText('');
    sessionRef.current?.sendText(text.trim());
    setState(current => current === 'listening' || current === 'speaking' ? 'processing' : current);
  }, [text]);

  const confirmMemoryEdit=()=>{
    const callId=journalUrl?.split('/').at(-1), session=sessionRef.current;
    if(!callId||!session?.active||!memoryEditor||pendingEdit.current)return;
    const {turnId,kind,text}=memoryEditor;
    const action:MemoryEditAction=kind==='forget'?{kind}:{kind,text:text.trim()};
    const parsed=clientEventSchema.safeParse({type:'memory_edit',callId,turnId,action});
    if(!parsed.success)return;
    pendingEdit.current={callId,turnId,action};
    setMemoryEditStatus('Проверяем изменение памяти…');
    session.editMemory(callId,turnId,action);
  };

  const exportJson = useCallback(async () => {
    let journal:unknown=null;
    if(journalUrl){try{const response=await fetch(journalUrl,{cache:'no-store'});if(response.ok)journal=await response.json();}catch{}}
    const value = JSON.stringify({ state, transcript, metrics, providers, journal }, null, 2);
    const url = URL.createObjectURL(new Blob([value], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `voice-call-${new Date().toISOString()}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }, [metrics, providers, state, transcript, journalUrl]);

  const callActive = ['connecting', 'listening', 'processing', 'speaking'].includes(state);
  const canReplay = inspectorOpen && (state==='ended' || (state==='error' && !sessionRef.current?.active)
    || (state==='listening' && muted));
  useEffect(()=>{
    if(!canReplay){reply.stop();setReplaying(false);setReplayError(false);}
  },[canReplay,reply]);
  useEffect(()=>()=>{
    reply.reset();
  },[reply]);
  useEffect(()=>{
    if(!hasReply || callActive)return;
    const timer=window.setTimeout(clearReply,5*60_000);
    return ()=>window.clearTimeout(timer);
  },[hasReply,callActive,clearReply]);
  const toggleReplay = ()=>{
    setReplayError(false);
    if(replaying){reply.stop();setReplaying(false);return;}
    setReplaying(true);
    void reply.play(()=>setReplaying(false)).catch(()=>{
      reply.stop();setReplaying(false);setReplayError(true);
    });
  };
  const canSend = callActive && state !== 'connecting' && !pendingEdit.current;
  const showComposer = callActive && composerOpen;
  const durationLabel = [Math.floor(duration / 60), duration % 60].map(value => String(value).padStart(2, '0')).join(':');

  useEffect(() => {
    if (canSend && showComposer && !inspectorOpen) textRef.current?.focus();
  }, [canSend, showComposer, inspectorOpen]);

  const stageTitle = callActive
    ? mode === 'voice' ? 'Голосовой разговор' : 'Текстовый разговор'
    : state === 'ended' ? 'Разговор завершён' : 'Поговорим?';

  return (
    <div className="app-shell">
      <header className="brand-row">
        <div className="brand">
          <span className="brand-mark"><AudioLines size={22} strokeWidth={2} aria-hidden="true" /></span>
          <span>{catalog?.name ?? 'Голос'}</span>
        </div>
        <button className="ghost-button settings-button" aria-haspopup="dialog" onClick={() => setInspectorOpen(true)}>
          <SlidersHorizontal size={17} aria-hidden="true" /> Настройки
        </button>
      </header>

      <main className="workspace">
        <section className={`call-stage ${callActive && mode === 'text' ? 'compact' : ''}`} aria-labelledby="stage-title">
          <VoiceField state={state} level={mode === 'voice' && !muted ? microphoneLevel : 0} />
          <div className="stage-copy">
            {callActive && <div className={`call-state ${state}`}>
              <span className="status-dot" aria-hidden="true" />
              <span role="status">{conversation === 'candidate' ? 'Слушаю…' : conversation === 'waiting' ? 'Жду вас' : stateLabels[state]}</span>
              <time aria-label="Длительность разговора">{durationLabel}</time>
            </div>}
            <h1 id="stage-title">{stageTitle}</h1>
            {!callActive && <p className="stage-description">Начните голосовой разговор или напишите сообщение.</p>}
            {callActive && mode === 'voice' && <p className="stage-description">
              {!inputReady ? 'Подключаю микрофон…' : muted ? 'Микрофон выключен' : microphoneLevel > 0.01 ? 'Микрофон принимает звук' : 'Микрофон включён'}
            </p>}
          </div>

          <div className="call-actions">
            {callActive ? (
              <>
                {mode === 'voice' && <>
                  <button className="ghost-button icon-button" onClick={toggleMute} aria-label="Выключить микрофон" aria-pressed={muted}
                    title={muted ? 'Включить микрофон' : 'Выключить микрофон'}>
                    {muted ? <MicOff size={20} aria-hidden="true" /> : <Mic size={20} aria-hidden="true" />}
                  </button>
                  <button className="ghost-button icon-button" onClick={() => setComposerOpen(open => !open)}
                    aria-label="Ввод текста" aria-pressed={composerOpen} title="Ввод текста">
                    <MessageSquare size={19} aria-hidden="true" />
                  </button>
                </>}
                <button className="ghost-button end-button" onClick={endCall}>
                  <PhoneOff size={18} aria-hidden="true" /> Завершить
                </button>
              </>
            ) : (
              <>
                <button className="primary-button" disabled={catalog === undefined || microphone.status === 'requesting'} onClick={() => void startCall('voice')}>
                  <Mic size={19} aria-hidden="true" /> Начать разговор
                </button>
                <button className="ghost-button" disabled={catalog === undefined} onClick={() => void startCall('text')}>
                  <MessageSquare size={18} aria-hidden="true" /> Написать
                </button>
              </>
            )}
          </div>
          {!callActive&&speakerSupported&&<label className="speaker-pilot-choice">
            <input type="checkbox" checked={speakerPilot} onChange={event=>setSpeakerPilot(event.target.checked)} />
            Различать собеседников · пилот
          </label>}
          {callActive&&mode==='voice'&&speakerState&&<div className="speaker-pilot" aria-label="Собеседники">
            <p role="status">{speakerState.enrolling?'Следующий определённый голос станет основным.':speakerState.primarySpeaker!==undefined?`Основной собеседник · S${speakerState.primarySpeaker}`:'Первый уверенно определённый голос станет основным автоматически.'}</p>
            <p className="speaker-pilot-note">Если голос пока не определён, обращение всё равно проверяется по смыслу. Можно говорить обычным образом; разговор с другими людьми отсеивается. После выключения микрофона голоса определяются заново.</p>
            {speakerTurn&&<p role="status">{speakerTurn.role==='unknown'?'Говорящий не определён':`${speakerTurn.role==='primary'?'Основной':'Гость'} · S${speakerTurn.speakerId}`} · {speakerTurn.decision==='assistant'?'обращение принято':speakerTurn.decision==='background'?'разговор в фоне':speakerTurn.reason==='cancelled_or_timeout'?'не удалось определить адресата вовремя':'адресат неясен'}</p>}
          </div>}
          {error && <p className="error-message" role="alert">{error}</p>}
          {memoryStatus&&<p role="status">{memoryStatus==='connecting'?'Подключаем личную память…':
            memoryStatus==='unavailable'?'Личная память сейчас недоступна.':
            memoryWriteFailed?'Часть разговора не удалось сохранить.':'Личная память подключена.'}</p>}
          {memoryEditStatus&&<p role="status">{memoryEditStatus}</p>}
          {callActive && recognizing && <p className="recognition-preview" role="status">{recognizing}</p>}
        </section>

        {(transcript.length > 0 || showComposer) && <section className="conversation-transcript" aria-label="Расшифровка">
          {transcript.length > 0 && <>
            <h2>Расшифровка</h2>
            <div className="transcript" role="log">
              {transcript.map(entry => (
                <article key={entry.id} className={entry.role}>
                  <div className="message-label">
                    <span title={entry.answerModel}>
                      {entry.role === 'user' ? entry.speaker ?? 'Вы' : 'Голос'}
                      {entry.role === 'assistant' && entry.answerModel && ` · ${answerModelLabel(entry.answerModel)}`}
                    </span><time>{entry.time}</time>
                  </div>
                  <p id={entry.deliveryId?entry.id:undefined}>{entry.text}</p>
                  {callActive&&entry.saved&&entry.turnId!==undefined&&(memoryEditor?.turnId===entry.turnId?
                    <form className="memory-controls" onSubmit={event=>{event.preventDefault();confirmMemoryEdit();}}>
                      {memoryEditor.kind==='replace'&&<label>Исправленный текст
                        <textarea value={memoryEditor.text} maxLength={MAX_UTTERANCE_CHARS} disabled={!!pendingEdit.current}
                          onChange={event=>setMemoryEditor({...memoryEditor,text:event.target.value})}/>
                      </label>}
                      <button type="submit" className="ghost-button" disabled={!!pendingEdit.current||
                        memoryEditor.kind==='replace'&&!memoryEditor.text.trim()}>
                        {memoryEditor.kind==='forget'?'Подтвердить удаление':'Сохранить исправление'}
                      </button>
                      <button type="button" className="ghost-button" disabled={!!pendingEdit.current}
                        onClick={()=>setMemoryEditor(undefined)}>Отмена</button>
                    </form>:
                    <div className="memory-controls" aria-label="Личная память">
                      <button type="button" className="ghost-button" disabled={!!pendingEdit.current}
                        onClick={()=>setMemoryEditor({turnId:entry.turnId!,kind:'replace',text:entry.text})}>Исправить в памяти</button>
                      <button type="button" className="ghost-button" disabled={!!pendingEdit.current}
                        onClick={()=>setMemoryEditor({turnId:entry.turnId!,kind:'forget',text:''})}>Забыть реплику</button>
                    </div>)}
                </article>
              ))}
            </div>
          </>}
          {showComposer && <form className="composer" onSubmit={event => { event.preventDefault(); sendText(); }}>
            <input ref={textRef} value={text} disabled={!canSend} onChange={event => setText(event.target.value)}
              placeholder="Введите сообщение" aria-label="Сообщение" maxLength={MAX_UTTERANCE_CHARS} />
            <button type="submit" className="primary-button icon-button" aria-label="Отправить" disabled={!canSend || !text.trim()}>
              <ArrowUp size={21} aria-hidden="true" />
            </button>
          </form>}
        </section>}
      </main>

      <footer className="status-bar">
        <span className={`connection-status ${serviceConnected === true ? 'connected' : ''}`} role="status">
          <span className="status-dot" aria-hidden="true" />
          {serviceConnected === null ? 'Проверяю подключение' : serviceConnected ? 'Локальный сервис подключён' : 'Локальный сервис недоступен'}
        </span>
        <button className="status-button" onClick={() => setInspectorOpen(true)} aria-haspopup="dialog">
          {microphone.status === 'denied' || muted ? <MicOff size={15} aria-hidden="true" /> : <Mic size={15} aria-hidden="true" />}
          {muted ? 'Микрофон выключен' : microphoneLabels[microphone.status]}
        </button>
      </footer>

      <dialog ref={inspectorRef} className="inspector" aria-labelledby="inspector-title" onCancel={() => setInspectorOpen(false)}>
        {inspectorOpen && <div className="inspector-content">
          <header className="inspector-heading">
            <h2 id="inspector-title">Настройки</h2>
            <button className="ghost-button icon-button" aria-label="Закрыть настройки" onClick={() => setInspectorOpen(false)}>
              <X size={20} aria-hidden="true" />
            </button>
          </header>

          {catalog && <section>
            <label htmlFor="persona">Личность</label>
            <select id="persona" value={personaId} disabled={callActive} onChange={event => choosePersona(event.target.value)}>
              {catalog.personas.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
            {persona && <p>{persona.description} Голос — {persona.voice}.</p>}
          </section>}
          <section>
            <label htmlFor="instructions">Свой характер (необязательно)</label>
            <textarea id="instructions" value={instructions} maxLength={4000} rows={3}
              disabled={callActive||catalog?.protectedModeV1===1} onChange={event => setInstructions(event.target.value)}
              placeholder="Например, отвечай кратко и спокойно" />
            {catalog?.protectedModeV1===1&&<p>Характер задаётся настройками продукта.</p>}
          </section>

          <section className="microphone-permission">
            <h3>Микрофон</h3>
            <p role="status">{microphoneLabels[microphone.status]}</p>
            {microphone.status === 'denied' && <p>Разрешите микрофон в настройках сайта рядом с адресом браузера, затем проверьте снова.</p>}
            {microphone.status === 'missing' && <p>Подключите микрофон и проверьте, что он выбран в браузере.</p>}
            {microphone.status === 'busy' && <p>Закройте приложения, использующие микрофон, и проверьте системные разрешения.</p>}
            {microphone.status === 'requesting' && <p>Подтвердите доступ в окне браузера.</p>}
            {!callActive && microphone.status === 'requesting' && <button className="ghost-button" onClick={microphone.cancel}>Отменить проверку</button>}
            {!callActive && !['granted', 'requesting', 'insecure'].includes(microphone.status) &&
              <button className="ghost-button" onClick={() => void microphone.request()}>
                {microphone.status === 'denied' ? 'Проверить снова' : 'Проверить микрофон'}
              </button>}
          </section>

          <section>
            <div className="section-heading">
              <h3>Провайдеры</h3>
              <button className="ghost-button icon-button" onClick={() => void refreshHealth()} aria-label="Обновить статус" title="Обновить статус">
                <RotateCw size={17} aria-hidden="true" />
              </button>
            </div>
            <dl>
              <div><dt>Речевой движок</dt><dd>{voiceEngine}</dd></div>
              <div><dt>Распознавание</dt><dd>{providers.stt ? 'настроено' : 'недоступно'}</dd></div>
              <div><dt>Синтез речи</dt><dd>{ttsReady ? 'доступен' : 'недоступен'}</dd></div>
              <div><dt>Языковая модель</dt><dd>{providers.llm ? 'доступна' : 'недоступна'}</dd></div>
            </dl>
          </section>

          {hasReply && <section>
            <h3>Последний ответ</h3>
            <p>{reply.partial ? 'Фрагмент' : 'Полученный звук'} · {reply.duration.toFixed(1)} с. Только голос помощницы, без микрофона и Jev.</p>
            <div className="journal-actions">
              <button className="ghost-button" disabled={!canReplay} onClick={toggleReplay}>
                {replaying ? 'Остановить' : 'Переслушать'}
              </button>
              <button className="ghost-button" onClick={clearReply}>Удалить звук</button>
            </div>
            {!canReplay && <p>Дождитесь конца ответа и выключите микрофон или завершите разговор.</p>}
            {replayError && <p role="alert">Не удалось воспроизвести фрагмент.</p>}
            <p>До минуты звука хранится в этой вкладке. Удалится через 5 минут после звонка или при начале нового.</p>
          </section>}

          <section>
            <h3>Журнал звонка</h3>
            {callActive && <button className="ghost-button" onClick={() => {
              sessionRef.current?.markProblem();
              setProblemMarks(count => count + 1);
            }}>Отметить сбой</button>}
            {problemMarks > 0 && <p role="status">Отметок в журнале: {problemMarks}</p>}
            {(metrics.length > 0 || recoveries > 0) && <div className="metrics">
              {recoveries > 0 && <p>Возвратов после паузы: {recoveries}</p>}
              {metrics.map(metric => <p key={`${metric.name}-${metric.turnId ?? 0}`}>
                {metricLabels[metric.name] || metric.name} · {metric.value} мс
              </p>)}
            </div>}
            <div className="journal-actions">
              <button className="ghost-button" onClick={exportJson}><Download size={17} aria-hidden="true" /> Экспорт JSON</button>
              {journalUrl && <a href={journalUrl} target="_blank" rel="noreferrer">Открыть журнал</a>}
            </div>
            <p>Журналы активных и трёх последних завершённых звонков хранятся до перезапуска сервера. В журнале сохраняется расшифровка.</p>
          </section>
        </div>}
      </dialog>
    </div>
  );
}

export default App;
