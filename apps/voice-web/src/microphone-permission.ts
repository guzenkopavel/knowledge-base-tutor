export type MicrophonePermission='unknown'|'prompt'|'granted'|'denied'|'requesting'|'missing'|'busy'|'unavailable'|'insecure';
export function microphoneFailure(error:unknown):MicrophonePermission{
 const name=error instanceof Error?error.name:'';
 return name==='NotAllowedError'||name==='SecurityError'?'denied':name==='NotFoundError'?'missing':name==='NotReadableError'?'busy':'unavailable';
}
export async function readMicrophonePermission(browser:Navigator,secure:boolean):Promise<MicrophonePermission>{
 if(!secure)return 'insecure';
 try{return (await browser.permissions.query({name:'microphone' as PermissionName})).state;}catch{return 'unknown';}
}
export async function requestMicrophoneAccess(browser:Navigator,secure:boolean):Promise<MicrophonePermission>{
 if(!secure)return 'insecure';
 if(!browser.mediaDevices?.getUserMedia)return 'unavailable';
 try{const stream=await browser.mediaDevices.getUserMedia({audio:true});stream.getTracks().forEach(t=>t.stop());return 'granted';}
 catch(error){return microphoneFailure(error);}
}
