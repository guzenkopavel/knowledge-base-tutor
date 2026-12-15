import { createHash, timingSafeEqual } from 'node:crypto';

export type IntegrationService = 'agent-profile' | 'user-profile' | 'memory';
export type IntegrationCredentialAuthority = Readonly<{
  permits:(applicationId:string,service:IntegrationService,baseUrl:string,token:string)=>boolean;
}>;
export type IntegrationCredentialBinding = Readonly<{
  applicationId:string; service:IntegrationService; baseUrl:string; tokenSha256:string;
}>;

/** Local pilot registry provisioned independently from call settings. The owner
 * must verify each binding when provisioning and revoke ProductAdmission if its
 * credential or registry changes. It is not a distributed credential service. */
export function createLocalIntegrationCredentialAuthority(
  bindings:readonly IntegrationCredentialBinding[],
):IntegrationCredentialAuthority {
  if(!Array.isArray(bindings)||bindings.length<1||bindings.length>256)throw new Error('Invalid integration credential registry');
  const rows=bindings.map(binding=>{
    let url:URL;
    try {url=new URL(binding.baseUrl);} catch {throw new Error('Invalid integration credential registry');}
    const local=['127.0.0.1','localhost','[::1]'].includes(url.hostname);
    if(!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/.test(binding.applicationId)||
      !['agent-profile','user-profile','memory'].includes(binding.service)||
      !/^[a-f0-9]{64}$/.test(binding.tokenSha256)||url.username||url.password||url.search||url.hash||
      (local?!['http:','https:'].includes(url.protocol):url.protocol!=='https:'))
      throw new Error('Invalid integration credential registry');
    return {applicationId:binding.applicationId,service:binding.service,
      baseUrl:url.toString().replace(/\/$/,''),hash:Buffer.from(binding.tokenSha256,'hex')};
  });
  // The same service credential cannot be assigned to different applications.
  for(let i=0;i<rows.length;i++)for(let j=i+1;j<rows.length;j++){
    const a=rows[i]!,b=rows[j]!;
    if(a.service===b.service&&timingSafeEqual(a.hash,b.hash)&&a.applicationId!==b.applicationId)
      throw new Error('Invalid integration credential registry');
  }
  return Object.freeze({permits(applicationId:string,service:IntegrationService,baseUrl:string,token:string){
    try {
      const url=new URL(baseUrl).toString().replace(/\/$/,'');
      const hash=createHash('sha256').update(token).digest();
      return rows.some(row=>row.applicationId===applicationId&&row.service===service&&row.baseUrl===url&&
        timingSafeEqual(row.hash,hash));
    } catch {return false;}
  }});
}

export function credentialPermitted(authority:IntegrationCredentialAuthority|undefined,
  applicationId:string,service:IntegrationService,baseUrl:string,token:string):boolean {
  try {return authority?.permits(applicationId,service,baseUrl,token)===true;} catch {return false;}
}
