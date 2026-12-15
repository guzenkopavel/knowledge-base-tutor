import {useCallback, useEffect, useRef, useState} from 'react';
import {microphoneFailure, readMicrophonePermission, requestMicrophoneAccess, type MicrophonePermission} from './microphone-permission';

export function useMicrophonePermission() {
 const [status, setStatus] = useState<MicrophonePermission>('unknown');
 const pending = useRef(false);
 const generation = useRef(0);
 const mounted = useRef(true);
 const refresh = useCallback(async () => {
  const attempt = generation.current;
  const value = await readMicrophonePermission(navigator, window.isSecureContext);
  if (mounted.current && !pending.current && attempt === generation.current) {
   setStatus(previous => value === 'unknown' ? previous : value);
  }
 }, []);
 useEffect(() => {
  mounted.current = true;
  let permission: PermissionStatus | undefined;
  let disposed = false;
  void refresh();
  void navigator.permissions?.query({name: 'microphone' as PermissionName}).then(value => {
   if (!disposed) { permission = value; value.addEventListener('change', refresh); }
  }).catch(() => {});
  window.addEventListener('focus', refresh);
  return () => {
   disposed = true; mounted.current = false; generation.current++;
   permission?.removeEventListener('change', refresh);
   window.removeEventListener('focus', refresh);
  };
 }, [refresh]);
 const starting = useCallback(() => {
  generation.current++; pending.current = true; setStatus('requesting');
 }, []);
 const granted = useCallback(() => { pending.current = false; setStatus('granted'); }, []);
 const failed = useCallback((error: unknown) => { pending.current = false; setStatus(microphoneFailure(error)); }, []);
 const cancel = useCallback(() => {
  generation.current++; pending.current = false; setStatus('unknown'); void refresh();
 }, [refresh]);
 const request = useCallback(async () => {
  if (pending.current) return;
  starting(); const attempt = generation.current;
  const value = await requestMicrophoneAccess(navigator, window.isSecureContext);
  // getUserMedia cannot be aborted; its tracks are released even after cancellation.
  if (mounted.current && attempt === generation.current) { pending.current = false; setStatus(value); }
 }, [starting]);
 return {status, request, refresh, starting, granted, failed, cancel};
}
