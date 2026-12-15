import type { IncomingMessage } from 'node:http';
import { createHash, timingSafeEqual } from 'node:crypto';
import { z } from 'zod';
import { personaIdSchema } from '@voice/voice-protocol';

const id = z.string().min(1).max(128);
const scopeSchema = z.object({
  applicationId: id,
  tenantId: id,
  recipientId: id,
  subjectId: id.nullable(),
  contactId: id,
  channelId: id,
  audience: z.array(id).min(1).max(64),
  personaIds: z.array(personaIdSchema).min(1).max(64),
  actions: z.array(z.enum(['call', 'diagnostics', 'memory.manage', 'generation'])).max(4),
  revision: id,
  expiresAt: z.number().int().positive().safe(),
}).strict();

export type ProductScope = z.infer<typeof scopeSchema>;

/** Issued only by a trusted server-side authority after authenticating the product.
 * The signal must abort on revocation, disconnection or any change to the scope. */
export type ProductLease = {
  scope: ProductScope;
  signal: AbortSignal;
  current: () => boolean;
};

export type ProductAuthority = {
  resolve: (request: IncomingMessage) => Promise<ProductLease | null>;
};

/** Local server-to-server adapter. Product keys and references belong only on the
 * trusted side of the proxy; neither a browser-supplied identity nor a URL is used. */
export function createLocalProductAuthority(registrations: readonly {applicationId:string;key:string}[],
  resolveReference:(applicationId:string,reference:string)=>Promise<ProductLease|null>): ProductAuthority {
  const token=/^[A-Za-z0-9_-]{32,256}$/;
  if(!registrations.length||registrations.length>64||new Set(registrations.map(r=>r.applicationId)).size!==registrations.length||
    new Set(registrations.map(r=>r.key)).size!==registrations.length||registrations.some(r=>!id.safeParse(r.applicationId).success||!token.test(r.key)))
    throw new Error('Invalid product service registration');
  const hash=(value:string)=>createHash('sha256').update(value).digest();
  const keys=registrations.map(r=>({applicationId:r.applicationId,digest:hash(r.key)}));
  return {async resolve(request){
    const key=request.headers['x-voice-product-key'],reference=request.headers['x-voice-access-ref'];
    if(typeof key!=='string'||typeof reference!=='string'||!token.test(key)||!token.test(reference))return null;
    const digest=hash(key);let applicationId:string|undefined;
    for(const registration of keys)if(timingSafeEqual(registration.digest,digest))applicationId=registration.applicationId;
    if(!applicationId)return null;
    const lease=await resolveReference(applicationId,reference);
    return lease?.scope.applicationId===applicationId?lease:null;
  }};
}

export type ProductAdmission = {
  scope: ProductScope;
  signal: AbortSignal;
  current: () => boolean;
};

/** Fail closed: headers are never interpreted as an identity by Voice API itself. */
export async function admitProduct(authority: ProductAuthority, request: IncomingMessage): Promise<ProductAdmission | null> {
  const remote = request.socket.remoteAddress;
  if (remote !== '127.0.0.1' && remote !== '::1' && remote !== '::ffff:127.0.0.1') return null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const lease = await Promise.race([
      authority.resolve(request),
      new Promise<null>(resolve => { timer = setTimeout(() => resolve(null), 1000); timer.unref(); }),
    ]);
    if (!lease || !(lease.signal instanceof AbortSignal) || typeof lease.current !== 'function') return null;
    const parsed = scopeSchema.safeParse(lease.scope);
    if (!parsed.success) return null;
    const scope = parsed.data;
    const current = () => {
      try { return !lease.signal.aborted && Date.now() < scope.expiresAt && lease.current() === true; }
      catch { return false; }
    };
    return current() ? {scope, signal:lease.signal, current} : null;
  } catch { return null; }
  finally { clearTimeout(timer); }
}

/** A journal is owned by an exact recipient and audience, not by the public call ID. */
export function sameProductRecipient(left: ProductScope, right: ProductScope): boolean {
  const leftAudience = [...left.audience].sort();
  const rightAudience = [...right.audience].sort();
  return left.applicationId === right.applicationId && left.tenantId === right.tenantId &&
    left.recipientId === right.recipientId && left.subjectId === right.subjectId &&
    left.contactId === right.contactId && left.channelId === right.channelId &&
    left.revision === right.revision && left.audience.length === right.audience.length &&
    leftAudience.every((id, index) => id === rightAudience[index]);
}
