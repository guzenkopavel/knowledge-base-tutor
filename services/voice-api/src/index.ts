import {bindProductTurn,type SourcePolicy} from './product-turn.ts';
import {bindCallMemory,type MemoryPolicy} from './call-memory.ts';
import {MAX_VOICE_MESSAGE_BYTES} from '@voice/voice-protocol';
import {zonosReady} from './providers/zonos.ts';
import {llmReachable,llmModel,llmConfigured,isCloudLlm} from './providers/llm.ts';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { resolve, extname, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { WebSocketServer, WebSocket } from 'ws';
import { readConfig, type Config } from './config.ts';
import { ttsProvider } from './providers/tts.ts';
import { TTS_BUDGET_LIMITS,quotaGroup } from './providers/tts-budget.ts';
import { sttProvider } from './providers/stt.ts';
import { CallSession, type CallDependencies } from './call.ts';
import { recordedPhrases, type RecordedPhrase } from './reaction-pack.ts';
import { loadProject } from './project.ts';
import { WaitingPhrases } from './waiting-phrases.ts';
import { warmConvfill } from './providers/convfill.ts';
import { CallJournal } from './diagnostics.ts';
import { jevModel } from './providers/jev.ts';
import { talkerModel,warmTalker } from './providers/talker.ts';
import { talkerEnabled } from './talker-reply.ts';
import {clientEventSchema} from '@voice/voice-protocol';
import {admitProduct,sameProductRecipient,type ProductAuthority,type ProductAdmission,type ProductScope} from './product-access.ts';
import {bindAgentProfile,type AgentProfilePolicy} from './agent-profile-binding.ts';
import { Accounts } from './accounts.ts';
import { accountHttp } from './account-http.ts';
import { preparePersonalMemory, type PersonalMemoryRuntime } from './personal-memory-runtime.ts';

const isLocalHost = (host: string | undefined) => /^(127\.0\.0\.1|localhost)(:\d+)?$/i.test(host ?? '');

export function validOrigin(origin:string|undefined,port:number,publicOrigin=''){
  if(!origin)return false;
  if(publicOrigin)return origin===publicOrigin;
  return [`http://127.0.0.1:${port}`,`http://localhost:${port}`,'http://127.0.0.1:5173','http://localhost:5173'].includes(origin);
}
const contentTypes:Record<string,string>={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.svg':'image/svg+xml','.png':'image/png','.woff2':'font/woff2','.ico':'image/x-icon'};
export type VoiceHealth={engine:'legacy'|'pipecat';ready:boolean;model:string|null;error:string|null};
export async function prepareAccounts(config:Config):Promise<Accounts|undefined>{
  if(config.VOICE_AUTH_MODE==='demo')return undefined;
  const project=loadProject(config);
  return Accounts.open(config.VOICE_ACCOUNT_DIR,project.catalog.personas.map(persona=>persona.id),
    {manageMemory:config.VOICE_PERSONAL_MEMORY==='1'});
}
export function createVoiceServer(config:Config,voice:VoiceHealth={engine:config.VOICE_ENGINE,ready:config.VOICE_ENGINE==='legacy',model:null,error:config.VOICE_ENGINE==='pipecat'?'Речевой движок не готов. Для локального запуска используйте npm start.':null}, options:{staticRoot?:string;callDependencies?:Partial<CallDependencies>;productAuthority?:ProductAuthority;accounts?:Accounts;agentProfile?:AgentProfilePolicy;memory?:MemoryPolicy;sources?:SourcePolicy;personalMemory?:PersonalMemoryRuntime}={}){
  if((config.VOICE_PERSONAL_MEMORY==='1')!==Boolean(options.personalMemory)||
      options.personalMemory&&(!options.accounts||options.sources||options.memory))
    throw new Error('Неверная настройка личной памяти.');
  if((config.VOICE_AUTH_MODE==='password')!==Boolean(options.accounts)||options.accounts&&options.productAuthority)
    throw new Error('Неверная настройка защищённого входа.');
  const authority=options.accounts??options.productAuthority;
  if(options.sources&&!authority)throw new Error('Product sources require protected admission');
  if(options.memory&&!authority)throw new Error('Memory requires protected product admission');
  if(options.accounts&&(options.memory||options.sources))throw new Error('Личная память требует штатной настройки.');
  if(options.agentProfile&&!authority)throw new Error('Agent Profile requires protected product admission');
  const project = loadProject(config);
  if(options.personalMemory&&!options.personalMemory.matches(project))
    throw new Error('Изменилась карта персонажей личной памяти.');
  const memoryPolicy=options.personalMemory?.policy??options.memory;
  const sourcePolicy=options.personalMemory?.sources??options.sources;
  const recordings = new Map<string, RecordedPhrase[]>();
  for (const [persona, phrases] of project.packs) {
    const profile = project.configs.get(persona)!;
    recordings.set(persona, recordedPhrases(profile,phrases));
  }
  const tts = ttsProvider(project.defaultConfig);
  const banks = new Map<string, { phrases: WaitingPhrases; ready: Promise<void> }>();
  function bankFor(profile: Config) {
    const speaker = ttsProvider(profile);
    const key = JSON.stringify([speaker.name, speaker.model, speaker.voice, speaker.instruction, 'cacheKey' in speaker?speaker.cacheKey:'']);
    let bank = banks.get(key);
    if (!bank) {
      const phrases = new WaitingPhrases();
      bank = { phrases, ready: phrases.prepare(profile) };
      banks.set(key, bank);
    }
    return bank;
  }
  async function warmup() {
    await Promise.all([recordings.has(project.catalog.defaultPersonaId) ? undefined : bankFor(project.defaultConfig).ready,
      config.CONVFILL_MODE === 'live' && isCloudLlm(config) && config.GLM_VOICE_OUTPUT === 'stream'
        ? warmConvfill(config.OLLAMA_URL).catch(() => {}) : undefined,
      config.VOICE_TALKER_MODE==='pilot'&&talkerEnabled(config) ? warmTalker(config.OLLAMA_URL).catch(() => {}) : undefined]);
  }
  const stt=sttProvider(config);
  const root=options.staticRoot ? resolve(options.staticRoot) : undefined;
  const sessions=new Map<WebSocket,CallSession>();
  const starting=new Set<WebSocket>();
  const journals:CallJournal[]=[];
  const journalScopes=new Map<string,ProductScope>();
  const activeJournals=new Set<string>();
  const removeJournal=(journal:CallJournal)=>{const index=journals.indexOf(journal);if(index>=0)journals.splice(index,1);activeJournals.delete(journal.id);journalScopes.delete(journal.id);};
  const pruneJournals=()=>{
    while(journals.filter(j=>!activeJournals.has(j.id)).length>3){
      removeJournal(journals.find(j=>!activeJournals.has(j.id))!);
    }
  };
  const server=createServer(async(req,res)=>{
    const host=req.headers.host;
    if(!isLocalHost(host)){res.writeHead(403);res.end();return;}
    res.setHeader('X-Content-Type-Options','nosniff');
    res.setHeader('Referrer-Policy','no-referrer');
    let pathname:string;
    try{pathname=decodeURIComponent(new URL(req.url||'/',`http://127.0.0.1:${config.PORT}`).pathname);}catch{res.writeHead(400);res.end();return;}
    if(options.accounts&&await accountHttp(req,res,pathname,config,options.accounts,origin=>validOrigin(origin,config.PORT,config.PUBLIC_ORIGIN)))return;
    if(req.method!=='GET'){res.writeHead(405);res.end();return;}
    const publicShell=Boolean(options.accounts&&(pathname==='/'||pathname==='/index.html'||pathname==='/voice-icon.svg'||
      pathname==='/capture-worklet.js'||pathname.startsWith('/assets/')));
    const admission=authority&&!publicShell?await admitProduct(authority,req):undefined;
    if(authority&&!publicShell&&!admission){res.writeHead(403,{'Cache-Control':'no-store'});res.end();return;}
    if (pathname === '/api/personas') {
      if(admission&&!admission.scope.actions.includes('call')){res.writeHead(403);res.end();return;}
      const personas=admission?project.catalog.personas.filter(p=>admission.scope.personaIds.includes(p.id)):project.catalog.personas;
      if(!personas.length){res.writeHead(403);res.end();return;}
      const catalog=admission?{...project.catalog,personas,defaultPersonaId:personas.some(p=>p.id===project.catalog.defaultPersonaId)?project.catalog.defaultPersonaId:personas[0].id,protectedModeV1:1}:project.catalog;
      if(admission&&!admission.current()){res.writeHead(403);res.end();return;}
      res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify(catalog));
      return;
    }
    if(pathname==='/api/health'){
      const capabilities={listenerFeedback:config.VOICE_ENGINE==='pipecat',playbackTelemetryV1:true,playbackReferenceV1:false,speakerRoutingV1:config.STT_PROVIDER==='grok'&&config.VOICE_ENGINE==='pipecat'&&isCloudLlm(config)};
      if(new URL(req.url!,`http://127.0.0.1:${config.PORT}`).searchParams.get('capabilities')==='1'){
        res.writeHead(200,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify({capabilities}));return;
      }
      const [reachable, ttsReady] = await Promise.all([llmReachable(config), project.defaultConfig.TTS_PROVIDER === 'zonos' ? zonosReady() : tts.configured]);
      const sttReady = stt.configured && (config.STT_PROVIDER !== 'vosk' || voice.ready);
      if(admission&&!admission.current()){res.writeHead(403);res.end();return;}
      res.setHeader('Content-Type','application/json');res.setHeader('Cache-Control','no-store');
      res.end(JSON.stringify({llm:{provider:config.LLM_PROVIDER,configured:llmConfigured(config),reachable,model:llmModel(config)},
        stt:{provider:stt.name,configured:sttReady,model:stt.model,verification:'checked-on-call'},
        tts:{provider:tts.name,configured:ttsReady,model:tts.model,voice:tts.voice,verification:'checked-on-call',
          budget:{scope:'single-process',multiReplicaSupported:false,quotaGroup:quotaGroup(tts.url,project.defaultConfig.TTS_QUOTA_GROUP),...tts.budget}},
        ...(admission?{}:{calls:{active:sessions.size,limit:config.MAX_CONCURRENT_CALLS}}),capabilities,
        voice,ready:voice.ready&&reachable&&sttReady&&ttsReady}));return;
    }
    if(pathname.startsWith('/api/diagnostics/')){
      const id=pathname.slice('/api/diagnostics/'.length);
      if((config.PUBLIC_ORIGIN||admission)&&id==='latest'){res.writeHead(404);res.end();return;}
      const journal=id==='latest'?journals.at(-1):journals.find(j=>j.id===id);
      res.setHeader('Content-Type','application/json');res.setHeader('Cache-Control','no-store');
      const owner=journal&&journalScopes.get(journal.id);
      if(!journal||(admission&&(!admission.current()||!admission.scope.actions.includes('diagnostics')||!owner||!sameProductRecipient(owner,admission.scope)))){res.writeHead(404);res.end(JSON.stringify({error:'Журнал звонка не найден'}));return;}
      res.end(JSON.stringify(journal.snapshot()));return;
    }
    if(!root||pathname.startsWith('/api/')||pathname==='/api'){res.writeHead(404);res.end();return;}
    const file=resolve(root, pathname==='/'?'index.html':`.${pathname}`);
    if(!file.startsWith(root+sep)||pathname.split('/').some(p=>p.startsWith('.'))){res.writeHead(404);res.end();return;}
    try{const data=await readFile(file);if(admission&&!admission.current()){res.writeHead(403);res.end();return;}res.setHeader('Content-Type',contentTypes[extname(file)]||'application/octet-stream');
      if(options.accounts&&(pathname==='/'||pathname==='/index.html')){
        res.setHeader('Cache-Control','no-store');
        res.end(data.toString('utf8').replace('</head>','<meta name="voice-auth-mode" content="password"><meta name="voice-protected-required" content="1"></head>'));
      }else res.end(data);}
    catch{res.writeHead(404,{'Content-Type':'text/plain; charset=utf-8'});res.end('Страница не найдена. Соберите интерфейс: npm run build.');}
  });
  const wss=new WebSocketServer({noServer:true,maxPayload:MAX_VOICE_MESSAGE_BYTES});
  const admissions=new WeakMap<WebSocket,ProductAdmission>();
  server.on('upgrade',(req,socket,head)=>{
    const host=req.headers.host;
    if(req.url!=='/ws'||!validOrigin(req.headers.origin,config.PORT,config.PUBLIC_ORIGIN)||!isLocalHost(host)){
      socket.write('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');socket.destroy();return;
    }
    void (async()=>{
      const admission=authority?await admitProduct(authority,req):undefined;
      if(socket.destroyed)return;
      if(authority&&(!admission||!admission.scope.actions.includes('call')||!admission.current())){
        socket.write('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');socket.destroy();return;
      }
      wss.handleUpgrade(req,socket,head,ws=>{if(admission)admissions.set(ws,admission);wss.emit('connection',ws,req);});
    })();
  });
  wss.on('connection',ws=>{
    let journal:CallJournal|undefined;
    const connectionLifetime=new AbortController();
    let characterSignal:AbortSignal|undefined;
    const admission=admissions.get(ws);let invalidated=false;let expiry:ReturnType<typeof setTimeout>|undefined;
    const invalidate=()=>{
      if(invalidated)return;invalidated=true;
      sessions.get(ws)?.end('access_revoked');
      if(journal)removeJournal(journal);
      if(ws.readyState===WebSocket.OPEN){ws.send(JSON.stringify({type:'ended',reason:'access_revoked'}));ws.close(1008,'Access revoked');}
    };
    const checkExpiry=()=>{if(!admission)return;if(!admission.current()){invalidate();return;}expiry=setTimeout(checkExpiry,Math.min(admission.scope.expiresAt-Date.now(),2_147_483_647));expiry.unref();};
    if(admission){admission.signal.addEventListener('abort',invalidate,{once:true});checkExpiry();}
    const send=(event:unknown)=>{if(invalidated)return;if(admission&&!admission.current()){invalidate();return;}if(ws.readyState===WebSocket.OPEN){if(ws.bufferedAmount>2_000_000){ws.close(1013,'Client too slow');return;}ws.send(JSON.stringify(event));}};
    let lastTextAt=0;
    ws.on('message',async(raw,binary)=>{
      if(invalidated)return;
      if(admission&&!admission.current()){invalidate();return;}
      if(binary){const buffer=Buffer.from(raw as Buffer);journal?.microphone(buffer);sessions.get(ws)?.audio(buffer);return;}
      let parsed:ReturnType<typeof clientEventSchema.parse>;
      try{const data=JSON.parse(raw.toString());const result=clientEventSchema.safeParse(data);
        if(!result.success){
          // Optional telemetry must never turn a playable call into a protocol failure.
          if(data?.type==='playback_cursor'||data?.type==='playback_reference')return;
          throw new Error('Invalid message');
        }
        parsed=result.data;
      }catch{send({type:'error',message:'Неверный формат сообщения.'});return;}
      if(parsed.type==='start'){
        if(sessions.has(ws)||starting.has(ws)){send({type:'error',message:'Разговор в этой вкладке уже начат.'});return;}
        characterSignal?.removeEventListener('abort',invalidate);characterSignal=undefined;
        if(parsed.protectedModeV1&&!admission){send({type:'ended',reason:'protected_mode_unavailable'});return;}
        // Old clients cannot clear private state on revocation. They remain
        // compatible with autonomous calls, but may not enter a protected call.
        if(admission&&parsed.protectedModeV1!==1){send({type:'ended',reason:'client_upgrade_required'});ws.close(1008,'Client upgrade required');return;}
        if(sessions.size+starting.size>=config.MAX_CONCURRENT_CALLS){send({type:'error',message:'Сейчас все линии для разговоров заняты. Попробуйте позвонить немного позже.'});send({type:'ended',reason:'busy'});ws.close(1000,'Call capacity reached');return;}
        const personaId = parsed.personaId ?? (admission&&!admission.scope.personaIds.includes(project.catalog.defaultPersonaId)
          ?project.catalog.personas.find(p=>admission.scope.personaIds.includes(p.id))?.id:project.catalog.defaultPersonaId);
        if(!personaId){send({type:'ended',reason:'unknown_persona'});return;}
        let profile = project.configs.get(personaId);
        if (!profile || (admission&&!admission.scope.personaIds.includes(personaId))) {
          send({type:'error', component:'persona', message:'Этой личности нет в проекте. Выберите другую в настройках.'});
          send({type:'ended', reason:'unknown_persona'});
          return;
        }
        if(admission&&(parsed.instructions||parsed.greeting)){
          send({type:'error',component:'persona',message:'Настройки личности задаются продуктом.'});
          send({type:'ended',reason:'client_settings_not_allowed'});return;
        }
        let validateCharacter:CallDependencies['validateCharacter'];
        if(admission&&options.agentProfile){
          const characterId=project.characterIds.get(personaId);
          if(!characterId){send({type:'ended',reason:'character_unavailable'});return;}
          try {
            const binding=options.agentProfile(admission.scope,personaId,characterId);
            if(binding){
              if(!(binding.lease?.signal instanceof AbortSignal))throw new Error('Character authority unavailable');
              characterSignal=binding.lease.signal;
              characterSignal.addEventListener('abort',invalidate,{once:true});
              starting.add(ws);
              const selected=await bindAgentProfile(profile,admission,characterId,binding,connectionLifetime.signal);
              if(invalidated||ws.readyState!==WebSocket.OPEN||!admission.current())return;
              profile=selected.config;validateCharacter=selected.validate;
            }
          } catch {
            characterSignal?.removeEventListener('abort',invalidate);characterSignal=undefined;
            if(!invalidated&&ws.readyState===WebSocket.OPEN){send({type:'error',component:'persona',message:'Настройки персонажа недоступны.'});send({type:'ended',reason:'character_unavailable'});}
            return;
          } finally {starting.delete(ws);}
        }
        const speaker = ttsProvider(profile);
        if(parsed.mode==='voice'&&!voice.ready){send({type:'error',message:voice.error||'Речевой движок не готов.'});send({type:'ended',reason:'voice_not_ready'});return;}
        journal=new CallJournal({engine:config.VOICE_ENGINE,turnModel:voice.model??'legacy',pipecat:config.VOICE_ENGINE==='pipecat'?'1.10.0':'none',stt:stt.model,sttProvider:stt.name,llm:llmModel(config),tts:speaker.model,voice:speaker.voice,project:project.catalog.projectId,persona:personaId,
          glmVoiceOutput:parsed.mode==='voice'&&isCloudLlm(config)?config.GLM_VOICE_OUTPUT:'whole',
          preemptiveMode:profile.VOICE_PREEMPTIVE,
          ...(parsed.mode==='voice'&&speaker.capabilities.spokenInterruption&&{
            configuredJevContext:profile.VOICE_JEV_CONTEXT,configuredDelayedAck:profile.VOICE_JEV_DELAYED_ACK,
            configuredSocialTalker:profile.VOICE_TALKER_SOCIAL,configuredLioraResponsive:profile.VOICE_LIORA_RESPONSIVE,
          }),
          ...(parsed.mode==='voice'&&speaker.capabilities.realtimeReply&&{
            configuredLoopGuard:profile.MISTRAL_TTS_LOOP_GUARD,
            configuredPreconnectMs:profile.MISTRAL_TTS_PRECONNECT==='1'?String(profile.MISTRAL_TTS_PRECONNECT_MS):'off',
          }),
          convfillMode:parsed.mode==='voice'&&isCloudLlm(config)&&config.GLM_VOICE_OUTPUT==='stream'?profile.CONVFILL_MODE:'off',
          talker:parsed.mode==='voice'&&!parsed.speakerRouting&&talkerEnabled(profile)
            ? profile.VOICE_TALKER_MODE==='openrouter'?profile.OPENROUTER_TALKER_MODEL??'off':talkerModel : 'off',
          jev:jevModel,jevMode:parsed.mode==='voice'&&config.OPENROUTER_API_KEY?config.JEV_MODE:'off'},2000,Boolean(admission));
        if(admission)journalScopes.set(journal.id,admission.scope);
        activeJournals.add(journal.id);journals.push(journal);pruneJournals();
        journal.record('server','call.start',{mode:parsed.mode,sampleRate:parsed.sampleRate});
        send({type:'call_info',callId:journal.id,dialogueTiming:1});
        if(invalidated||(admission&&!admission.current())){invalidate();return;}
        const callJournal=journal;
        // A bound role can change Jev eligibility. Re-filter approved assets for
        // that exact role instead of reusing the default persona's filtered list.
        const reactionPack=parsed.mode==='voice'&&recordings.has(personaId)
          ?validateCharacter?recordedPhrases(profile,project.packs.get(personaId)!):recordings.get(personaId)
          :undefined;
        let memory:CallDependencies['memory'];
        const characterId=project.characterIds.get(personaId);
        if(admission&&memoryPolicy&&characterId){
          const memoryState=(status:'connecting'|'ready'|'unavailable')=>{
            if(journal===callJournal)send({type:'memory_status',callId:callJournal.id,status});
          };
          if(options.personalMemory)memoryState('connecting');
          try{memory=bindCallMemory(memoryPolicy,admission,characterId,callJournal.id,options.personalMemory?{
            ready:memoryState,
            write:({turnId,kind,status})=>{
              if(journal===callJournal)send({type:'memory_write',callId:callJournal.id,turnId,kind,status});
            },
          }:undefined);}
          catch{
            callJournal.record('server','memory.unavailable',{reason:'binding'});
            if(options.personalMemory)memoryState('unavailable');
            // A broken binding is not evidence that a broader profile may be used.
            memory={input(){},preferences:async()=>{throw new Error('Memory unavailable');}};
          }
        }
        let readTurn:CallDependencies['readTurn'];
        if(admission&&characterId&&(memory?.preferences||sourcePolicy)){
          try{readTurn=bindProductTurn(admission,characterId,callJournal.id,memory,sourcePolicy);}
          catch{
            callJournal.record('server','context.unavailable',{reason:'binding'});
            readTurn=async()=>({degraded:true,answer:'Сейчас не могу проверить сведения для этого разговора.'});
          }
        }
        const call=new CallSession(profile,event=>{callJournal.server(event);send(event);
          if(admission&&event.type==='ended'&&event.reason==='access_revoked'){
            removeJournal(callJournal);if(!invalidated&&ws.readyState===WebSocket.OPEN)ws.close(1008,'Access revoked');
          }
        },()=>{
          sessions.delete(ws);activeJournals.delete(callJournal.id);
          const index=journals.indexOf(callJournal);if(index>=0){journals.splice(index,1);journals.push(callJournal);pruneJournals();}
        },{ activeCalls:()=>sessions.size, ...(reactionPack ? { reactionPack }
          : parsed.mode === 'voice' && !options.callDependencies?.phrases ? { phrases: bankFor(profile).phrases } : {}), ...options.callDependencies,
          ...(validateCharacter?{validateCharacter}:{}),memory,readTurn },(event,detail)=>{callJournal.record('server',event,detail);});
        sessions.set(ws,call);
        if(invalidated){call.end('access_revoked');return;}
        if(admission&&!admission.current()){invalidate();return;}
        // Listener reactions would otherwise use an old card before a new turn is validated.
        const startOptions=validateCharacter?{...parsed,listenerFeedback:undefined}:parsed;
        try{await call.start(startOptions);}catch(error){send({type:'error',message:error instanceof Error?error.message:'Не удалось начать звонок.'});call.end('start_failed');}
        return;
      }
      const call=sessions.get(ws);if(!call){send({type:'error',message:'Сначала начните разговор.'});return;}
      if(parsed.type==='memory_edit'){
        const {callId,turnId,action}=parsed;
        if(!options.personalMemory||journal?.id!==callId)return;
        const status=await call.editMemory(turnId,action);
        if(sessions.get(ws)===call)send({type:'memory_edit_result',callId,turnId,status});
        return;
      }
      if(parsed.type==='input_audio'){const pcm=Buffer.from(parsed.pcm,'base64');if(call.capturedAudio(parsed.startSample,pcm))journal?.microphone(pcm);return;}
      if(parsed.type==='playback_cursor'){call.playbackCursor(parsed);return;}
      if(parsed.type==='playback_reference'){call.playbackReference(parsed);return;}
      if(parsed.type==='diagnostic'){journal?.record('browser',parsed.name,{...parsed.detail,...(parsed.name==='marker'?call.diagnosticContext:{})});return;}
      if(parsed.type==='listener_started'){call.listenerStarted(parsed.utteranceId);journal?.record('browser','listener.started',{utteranceId:parsed.utteranceId});return;}
      if(parsed.type==='enroll_speaker'){call.enrollSpeaker();return;}
      if(parsed.type==='playback_progress'){call.playbackProgress(parsed.turnId,parsed.playedMs);return;}
      journal?.record('browser',`command.${parsed.type}`,parsed.type==='played'||parsed.type==='playback_done'?{turnId:parsed.turnId}:{});
      if(parsed.type==='end')call.end('user');
      if(parsed.type==='interrupt')call.interrupt();
      if(parsed.type==='mute')call.mute(parsed.muted);
      if(parsed.type==='shown')call.shown(parsed.turnId,parsed.deliveryId);
      if(parsed.type==='played')call.played(parsed.turnId,parsed.segmentId);
      if(parsed.type==='playback_control_ack')call.playbackControlAck(parsed);
      if(parsed.type==='playback_done')call.playbackDone(parsed.turnId);
      if(parsed.type==='text'){
        if(Date.now()-lastTextAt<200){send({type:'error',message:'Подождите немного перед следующим сообщением.'});return;}
        lastTextAt=Date.now();await call.text(parsed.text);
      }
    });
    ws.on('error',()=>sessions.get(ws)?.end('connection_error'));
    ws.on('close',()=>{connectionLifetime.abort();starting.delete(ws);clearTimeout(expiry);admission?.signal.removeEventListener('abort',invalidate);characterSignal?.removeEventListener('abort',invalidate);sessions.get(ws)?.end('connection_closed');});
  });
  const close=async()=>{
    for(const call of sessions.values())call.end('server_shutdown');
    for(const ws of wss.clients)ws.terminate();
    await new Promise<void>(r=>wss.close(()=>r()));
    await new Promise<void>(r=>server.close(()=>r()));
    try {await options.personalMemory?.close();}
    finally {await options.accounts?.close();}
  };
  const voiceFailed=(message:string)=>{voice.ready=false;voice.error=message;for(const call of sessions.values())call.voiceUnavailable(message);};
  return {server,close,voiceFailed,warmup};
}

if(process.argv[1] && import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
 void (async()=>{
  const config=readConfig();
  const accounts=await prepareAccounts(config);
  const voice:VoiceHealth={engine:config.VOICE_ENGINE,ready:config.VOICE_ENGINE==='legacy'||Boolean(config.VOICE_INPUT_TOKEN),model:config.VOICE_ENGINE==='pipecat'?'smart-turn-v3.2-cpu':null,error:null};
  let app:ReturnType<typeof createVoiceServer>;
  let personalMemory:PersonalMemoryRuntime|undefined;
  try{
    personalMemory=await preparePersonalMemory(config);
    app=createVoiceServer(config,voice,{accounts,personalMemory});
  }catch(error){await Promise.allSettled([accounts?.close(),personalMemory?.close()]);throw error;}
  const {server,close,warmup}=app;
  server.listen(config.PORT,config.BIND_HOST,()=>console.log(`Voice API · http://127.0.0.1:${config.PORT}`));
  server.on('error',()=>{console.error('Не удалось запустить сервер: проверьте, свободен ли выбранный порт.');process.exitCode=1;void close();});
  void warmup().catch(()=>console.error('Служебная реплика TTS не подготовлена. Проверьте доступ к провайдеру озвучивания.'));
  for(const signal of ['SIGINT','SIGTERM'] as const)process.once(signal,()=>{void close().finally(()=>process.exit(0));});
 })().catch((error:Error)=>{console.error('Не удалось запустить сервер:',error.message);process.exitCode=1;});
}
