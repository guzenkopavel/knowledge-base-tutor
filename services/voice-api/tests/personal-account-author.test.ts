import assert from 'node:assert/strict';
import test from 'node:test';
import { personalAccountAuthor } from '../src/personal-account-author.ts';
import type { ProductScope } from '../src/product-access.ts';

test('single-participant account author never accepts a guest, unknown speaker or another scope',()=>{
  const recipient='session.'+'a'.repeat(64);
  const scope:ProductScope={applicationId:'voice-web',tenantId:'default',recipientId:recipient,subjectId:'alice',
    contactId:'alice',channelId:'web',audience:[recipient],personaIds:['liora'],actions:['call'],revision:recipient,
    expiresAt:Date.now()+60_000};
  assert.equal(personalAccountAuthor(scope,{turnId:1,modality:'voice'}),'alice');
  assert.equal(personalAccountAuthor(scope,{turnId:2,modality:'text'}),'alice');
  for(const speaker of ['guest','unknown'] as const)
    assert.equal(personalAccountAuthor(scope,{turnId:3,modality:'voice',speaker}),null);
  for(const changed of [{audience:[recipient,'someone']},{recipientId:'someone'}, {contactId:'someone'},
    {applicationId:'another-app'}, {revision:'stale'}, {expiresAt:0}, {actions:[]}] as Partial<ProductScope>[])
    assert.equal(personalAccountAuthor({...scope,...changed},{turnId:4,modality:'voice'}),null);
});
