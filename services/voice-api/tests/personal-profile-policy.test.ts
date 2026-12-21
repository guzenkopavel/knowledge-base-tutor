import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { createLocalIntegrationCredentialAuthority } from '../src/integration-credentials.ts';
import { createPersonalProfilePolicy } from '../src/personal-profile-policy.ts';
import type { ProductScope } from '../src/product-access.ts';

const token='synthetic-profile-reader',baseUrl='http://127.0.0.1:55501/v1';
const credentialAuthority=createLocalIntegrationCredentialAuthority([{applicationId:'voice-web',service:'user-profile',baseUrl,
  tokenSha256:createHash('sha256').update(token).digest('hex')}]);
const endpoint={applicationId:'voice-web',baseUrl,token,credentialAuthority};
const recipient='session.'+'a'.repeat(64);
const scope:ProductScope={applicationId:'voice-web',tenantId:'default',recipientId:recipient,subjectId:'alice',
  contactId:'alice',channelId:'web',audience:[recipient],personaIds:['liora'],actions:['call'],revision:recipient,
  expiresAt:Date.now()+60_000};

test('personal profile policy binds the approved account, character, fields revision and reader',()=>{
  const policy=createPersonalProfilePolicy({endpoint,characters:['anna','other'],dictionaryRevision:1});
  const sources=policy(scope,'anna','call');assert.ok(sources?.profile);
  assert.equal(sources.profile.scope.characterId,'anna');assert.equal(sources.profile.scope.audience,'private');
  assert.equal(sources.profile.dictionaryRevision,1);assert.ok(sources.current());
  assert.equal(sources.verifiedAuthor({turnId:1,modality:'voice'}),'alice');
  assert.equal(sources.verifiedAuthor({turnId:2,modality:'voice',speaker:'guest'}),null);
  assert.equal(policy(scope,'unapproved','call'),null);
  assert.equal(policy({...scope,applicationId:'other'},'anna','call'),null);
  assert.throws(()=>policy({...scope,audience:[recipient,'other']},'anna','call'));
  assert.throws(()=>createPersonalProfilePolicy({endpoint:{...endpoint,token:'incorrect'},characters:['anna'],dictionaryRevision:1}));
  assert.throws(()=>createPersonalProfilePolicy({endpoint,characters:['anna'],dictionaryRevision:0}));
  assert.throws(()=>createPersonalProfilePolicy({endpoint,characters:['anna','anna'],dictionaryRevision:1}));
});
