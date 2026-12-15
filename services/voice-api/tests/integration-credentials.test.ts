import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { createLocalIntegrationCredentialAuthority } from '../src/integration-credentials.ts';

const token='only-a-fixture-secret';
const tokenSha256=createHash('sha256').update(token).digest('hex');
const entry={applicationId:'app-one',service:'memory' as const,baseUrl:'http://127.0.0.1:1234/v1',tokenSha256};

test('operator registry binds a credential to one product, endpoint and service',()=>{
  const authority=createLocalIntegrationCredentialAuthority([entry]);
  assert.equal(authority.permits('app-one','memory',entry.baseUrl,token),true);
  assert.equal(authority.permits('app-two','memory',entry.baseUrl,token),false);
  assert.equal(authority.permits('app-one','agent-profile',entry.baseUrl,token),false);
  assert.equal(authority.permits('app-one','memory','http://127.0.0.1:5678/v1',token),false);
  assert.equal(authority.permits('app-one','memory',entry.baseUrl,'wrong'),false);
  assert.throws(()=>createLocalIntegrationCredentialAuthority([entry,{...entry,applicationId:'app-two'}]));
  assert.throws(()=>createLocalIntegrationCredentialAuthority([{...entry,baseUrl:'http://external.example/v1'}]));
});
