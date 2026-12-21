import { credentialPermitted } from './integration-credentials.ts';
import { personalAccountAuthor } from './personal-account-author.ts';
import { personalContactFor } from './personal-memory-provision.ts';
import type { ProfileEndpoint } from './profile-client.ts';
import type { SourcePolicy } from './product-turn.ts';

/** Prepare a bounded, separately authorized profile projection for a personal pair. */
export function createPersonalProfilePolicy(options:Readonly<{
  endpoint:ProfileEndpoint;
  characters:readonly string[];
  dictionaryRevision:number;
  timeZone?:string;
}>):SourcePolicy{
  const characters=new Set(options.characters),endpoint=options.endpoint;
  const calendar=new Intl.DateTimeFormat('en-CA',{timeZone:options.timeZone,calendar:'iso8601',
    year:'numeric',month:'2-digit',day:'2-digit'});
  if(!characters.size||characters.size!==options.characters.length||
    [...characters].some(value=>!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/.test(value))||
    !Number.isSafeInteger(options.dictionaryRevision)||options.dictionaryRevision<1||
    endpoint.applicationId!=='voice-web'||!credentialPermitted(endpoint.credentialAuthority,
      endpoint.applicationId,'user-profile',endpoint.baseUrl,endpoint.token))
    throw new Error('Invalid personal profile configuration');
  return (scope,characterId)=>{
    if(!characters.has(characterId)||scope.applicationId!=='voice-web'||scope.tenantId!=='default')return null;
    const pair=personalContactFor(scope,characterId);
    return {
      verifiedAuthor:input=>personalAccountAuthor(scope,input),
      current:()=>scope.expiresAt>Date.now()&&credentialPermitted(endpoint.credentialAuthority,
        endpoint.applicationId,'user-profile',endpoint.baseUrl,endpoint.token),
      profile:{endpoint,scope:pair,dictionaryRevision:options.dictionaryRevision},
      personalProfile:{preferenceTimeoutMs:150,calendar},
    };
  };
}
