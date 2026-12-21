import type { FinalInput } from './call-memory.ts';
import type { ProductScope } from './product-access.ts';

/** The built-in product is operated with exactly one participant at the
 * microphone. This attests the account under that operating condition, not a
 * biometric identity. Caller must also check the live ProductAdmission. */
export function personalAccountAuthor(scope:ProductScope,input:FinalInput):string|null{
  if(input.speaker==='guest'||input.speaker==='unknown'||scope.applicationId!=='voice-web'||scope.tenantId!=='default'||
    scope.channelId!=='web'||!scope.subjectId||scope.contactId!==scope.subjectId||scope.audience.length!==1||
    scope.audience[0]!==scope.recipientId||scope.revision!==scope.recipientId||!scope.actions.includes('call')||
    !/^session\.[a-f0-9]{64}$/.test(scope.recipientId)||scope.expiresAt<=Date.now())return null;
  return scope.subjectId;
}
