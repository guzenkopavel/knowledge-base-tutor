import { createHash } from 'node:crypto';
import type { Config } from './config.ts';
import {
  createLocalIntegrationCredentialAuthority,
  type IntegrationService,
} from './integration-credentials.ts';
import { MemoryJournal } from './memory-journal.ts';
import { personalAccountAuthor } from './personal-account-author.ts';
import { createPersonalMemoryPolicy } from './personal-memory-policy.ts';
import { createPersonalProfilePolicy } from './personal-profile-policy.ts';
import { loadProject } from './project.ts';

export async function preparePersonalMemory(config:Config,project?:ReturnType<typeof loadProject>) {
  if(config.VOICE_PERSONAL_MEMORY==='0')return undefined;
  project??=loadProject(config);
  if(config.VOICE_AUTH_MODE!=='password'||project.characterIds.size!==project.catalog.personas.length)
    throw new Error('Для личной памяти задайте вход по паролю и постоянные идентификаторы всех персонажей.');
  const characters=[...new Set(project.characterIds.values())];
  const applicationId='voice-web';
  const credentials=[
    ['memory',config.VOICE_MEMORY_URL,config.VOICE_MEMORY_PROVISION_TOKEN],
    ['memory',config.VOICE_MEMORY_URL,config.VOICE_MEMORY_RUNTIME_TOKEN],
    ['user-profile',config.VOICE_PROFILE_URL,config.VOICE_PROFILE_PROVISION_TOKEN],
    ['user-profile',config.VOICE_PROFILE_URL,config.VOICE_PROFILE_READ_TOKEN],
  ] as const satisfies readonly (readonly [IntegrationService,string,string])[];
  const credentialAuthority=createLocalIntegrationCredentialAuthority(credentials.map(([service,baseUrl,token])=>({
    applicationId,service,baseUrl,tokenSha256:createHash('sha256').update(token).digest('hex'),
  })));
  const endpoints=credentials.map(([,baseUrl,token])=>({applicationId,baseUrl,token,credentialAuthority}));
  const [prepareMemory,memory,prepareProfile,profile]=endpoints;
  const sources=createPersonalProfilePolicy({
    endpoint:profile,characters,dictionaryRevision:config.VOICE_PROFILE_DICTIONARY_REVISION,
    timeZone:config.VOICE_PERSONAL_TIMEZONE,
  });
  const followup=config.VOICE_PERSONAL_FOLLOWUP==='1';
  const journal=await MemoryJournal.open(config.VOICE_MEMORY_JOURNAL_DIR,{
    rememberFamiliarAddress:true,followupTimeZone:followup?config.VOICE_PERSONAL_TIMEZONE:undefined,
  });
  try{
    const policy=createPersonalMemoryPolicy({
      endpoints:{memory:prepareMemory,profile:prepareProfile},memory,journal,characters,
      outputAgent:config.VOICE_MEMORY_OUTPUT_AGENT,verifiedAuthor:personalAccountAuthor,report:()=>{},followup,stories:config.VOICE_PERSONAL_STORIES==='1',
    });
    const mapping=JSON.stringify([...project.characterIds].sort());
    return {policy,sources,matches:(candidate:ReturnType<typeof loadProject>)=>
      mapping===JSON.stringify([...candidate.characterIds].sort()),async close(){
        await journal.drainWrites(5000);
        await journal.close();
      }};
  }catch(error){
    await journal.close();
    throw error;
  }
}

export type PersonalMemoryRuntime=NonNullable<Awaited<ReturnType<typeof preparePersonalMemory>>>;
