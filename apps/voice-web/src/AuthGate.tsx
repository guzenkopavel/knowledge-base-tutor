import React, { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import App from './App';

type Identity={login:string;expiresAt:number;memoryEnabled:boolean};
type SessionReply={mode?:string;authenticated?:boolean;login?:unknown;expiresAt?:unknown;memory?:unknown};
const CHANGE_KEY='voice.account.changed';

export function AuthGate(){
  const [identity,setIdentity]=useState<Identity|null|undefined>(undefined);
  const [register,setRegister]=useState(false);
  const [login,setLogin]=useState('');
  const [password,setPassword]=useState('');
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const generation=useRef(0);
  const announce=(kind:'lock'|'change')=>{
    try{localStorage.setItem(CHANGE_KEY,JSON.stringify({kind,id:crypto.randomUUID()}));}catch{/* The server also revokes open connections. */}
  };
  const verify=useCallback(async(retryOnline=false)=>{
    const revision=++generation.current;
    setIdentity(undefined);
    for(let attempt=0;attempt<3;attempt++){
      if(revision!==generation.current)return;
      try{
        const response=await fetch('/api/auth/session',{cache:'no-store',signal:AbortSignal.timeout(5000)});
        if(!response.ok)throw new Error('Вход временно недоступен.');
        const value=await response.json() as SessionReply;
        if(value.mode!=='password')throw new Error('Защищённый вход недоступен.');
        if(revision!==generation.current)return;
        if(value.authenticated===true&&typeof value.login==='string'&&typeof value.expiresAt==='number'&&value.expiresAt>Date.now()){
          setIdentity({login:value.login,expiresAt:value.expiresAt,memoryEnabled:value.memory==='enabled'});setError('');
        }else setIdentity(null);
        return;
      }catch{
        if(revision!==generation.current)return;
        if(retryOnline&&navigator.onLine&&attempt<2){
          await new Promise(resolve=>window.setTimeout(resolve,250*(attempt+1)));
          continue;
        }
        setIdentity(null);setError('Не удалось проверить вход. Проверьте соединение и попробуйте ещё раз.');
      }
    }
  },[]);
  useEffect(()=>{
    void verify();
    const pageHide=()=>{generation.current++;flushSync(()=>setIdentity(undefined));};
    const pageShow=()=>void verify(true);
    const offline=()=>{generation.current++;flushSync(()=>{setIdentity(null);setRegister(false);});setError('Соединение потеряно. Разговор остановлен.');};
    const accessLost=()=>{generation.current++;flushSync(()=>{setIdentity(null);setRegister(false);});setError('Срок входа закончился или доступ отозван. Войдите снова.');};
    const storage=(event:StorageEvent)=>{
      if(event.key!==CHANGE_KEY||!event.newValue)return;
      try{
        const value=JSON.parse(event.newValue) as {kind?:string};
        if(value.kind==='lock'){generation.current++;flushSync(()=>{setIdentity(null);setRegister(false);});setError('Вход изменён в другой вкладке.');}
        else if(value.kind==='change')void verify();
      }catch{/* Ignore unrelated storage data. */}
    };
    window.addEventListener('pagehide',pageHide);window.addEventListener('pageshow',pageShow);
    window.addEventListener('offline',offline);window.addEventListener('online',pageShow);
    window.addEventListener('storage',storage);window.addEventListener('voice:access-lost',accessLost);
    return ()=>{generation.current++;window.removeEventListener('pagehide',pageHide);window.removeEventListener('pageshow',pageShow);
      window.removeEventListener('offline',offline);window.removeEventListener('online',pageShow);
      window.removeEventListener('storage',storage);window.removeEventListener('voice:access-lost',accessLost);};
  },[verify]);
  useEffect(()=>{
    if(!identity)return;
    const timer=window.setTimeout(()=>void verify(),Math.max(1,Math.min(identity.expiresAt-Date.now(),2_147_000_000)));
    return ()=>window.clearTimeout(timer);
  },[identity,verify]);
  const submit=async(event:React.FormEvent)=>{
    event.preventDefault();if(busy)return;
    setBusy(true);setError('');
    try{
      const response=await fetch(register?'/api/auth/register':'/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({login,password}),signal:AbortSignal.timeout(15000)});
      const result=await response.json() as {error?:string};
      if(!response.ok)throw new Error(result.error??'Не удалось войти.');
      setPassword('');setRegister(false);announce('change');await verify();
    }catch(cause){setPassword('');setError(cause instanceof Error?cause.message:'Не удалось войти.');}
    finally{setBusy(false);}
  };
  const logout=async()=>{
    generation.current++;flushSync(()=>{setIdentity(null);setRegister(false);});setError('');announce('lock');
    try{
      const response=await fetch('/api/auth/logout',{method:'POST',signal:AbortSignal.timeout(5000)});
      if(!response.ok)throw new Error();
      announce('change');
    }catch{setError('Не удалось подтвердить выход на сервере. Разговор остановлен; проверьте соединение.');}
  };
  if(identity)return <><div className="account-bar"><span>Вы вошли как <strong>{identity.login}</strong> · личная память {identity.memoryEnabled?'включена':'выключена'}</span>
    <button type="button" onClick={()=>void logout()}>Выйти</button></div><App /></>;
  if(identity===undefined)return <main className="auth-page"><p role="status">Проверяем вход…</p></main>;
  return <main className="auth-page"><section className="auth-card" aria-labelledby="auth-title">
    <h1 id="auth-title">{register?'Создать аккаунт':'Войти в Голос'}</h1>
    <form onSubmit={event=>void submit(event)}>
      <label>Логин<input required minLength={3} maxLength={64} autoComplete="username" value={login}
        onChange={event=>setLogin(event.target.value)} /></label>
      <label>Пароль<input required minLength={12} maxLength={128} type="password" autoComplete={register?'new-password':'current-password'}
        value={password} onChange={event=>setPassword(event.target.value)} /></label>
      <p className="auth-rules">Логин: от 3 до 64 латинских букв, цифр, точек, дефисов или знаков подчёркивания. Первый знак: буква или цифра. Пароль: от 12 до 128 символов.</p>
      {error&&<p className="auth-error" role="alert">{error}</p>}
      <button className="auth-submit" disabled={busy} type="submit">{busy?'Подождите…':register?'Создать аккаунт':'Войти'}</button>
    </form>
    <button type="button" className="auth-switch" onClick={()=>{setRegister(!register);setError('');setPassword('');}}>
      {register?'У меня уже есть аккаунт':'Создать аккаунт'}
    </button>
  </section></main>;
}
