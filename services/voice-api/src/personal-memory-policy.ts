import { createHash } from 'node:crypto';
import type { FinalInput,MemoryPolicy,WriteOutcome } from './call-memory.ts';
import type { MemoryJournal } from './memory-journal.ts';
import { personalContactFor,retryPersonalContact,type PersonalProvisionEndpoints } from './personal-memory-provision.ts';
import type { ProductScope } from './product-access.ts';
import type { ProfileEndpoint } from './profile-client.ts';

/** The trusted product attests each input under the single-participant rule. */
export function createPersonalMemoryPolicy(options:Readonly<{
  endpoints:PersonalProvisionEndpoints;
  memory:ProfileEndpoint;
  journal:MemoryJournal;
  characters:readonly string[];
  outputAgent:string;
  followup?:boolean;
  stories?:boolean;
  verifiedAuthor:(scope:ProductScope,input:FinalInput)=>string|null;
  report:(outcome:WriteOutcome)=>void;
}>):MemoryPolicy{
  const characters=new Set(options.characters);
  if(!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/.test(options.outputAgent)||
    !characters.size||characters.size!==options.characters.length||
    [...characters].some(value=>!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/.test(value)))
    throw new Error('Invalid personal memory characters');
  return (scope,characterId,callId)=>{
    if(!characters.has(characterId))return null;
    if(!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,90}$/.test(callId))throw new Error('Invalid call');
    const pair=personalContactFor(scope,characterId);
    const digest=createHash('sha256').update(JSON.stringify([
      scope.applicationId,scope.tenantId,scope.subjectId,characterId,callId])).digest('hex');
    return {endpoint:options.memory,journal:options.journal,contact:{...pair,clientSession:'voice.'+digest},
      write:true,outputAgent:options.outputAgent,read:{profileIntegration:true,mode:'personal-address',recall:true},
      followup:options.followup,stories:options.stories,
      async prepare(admission){
        const prepared=await retryPersonalContact(options.endpoints,admission,characterId);
        if(prepared.relationId!==pair.relationId)throw new Error('Personal contact changed');
      },
      verifiedAuthor:input=>options.verifiedAuthor(scope,input),report:options.report};
  };
}
