import { createHash } from 'node:crypto';
import { createLocalIntegrationCredentialAuthority, type IntegrationService } from '../src/integration-credentials.ts';

/** Fake operator registration, independent of the selected call's application. */
export function fixtureEndpoint(baseUrl:string,services:readonly IntegrationService[],
  token='temporary-voice-integration-fixture-token',timeoutMs=1000){
  const tokenSha256=createHash('sha256').update(token).digest('hex');
  const credentialAuthority=createLocalIntegrationCredentialAuthority(services.map(service=>({
    applicationId:'voice-pilot',service,baseUrl,tokenSha256,
  })));
  return {applicationId:'voice-pilot',baseUrl,token,timeoutMs,credentialAuthority};
}
