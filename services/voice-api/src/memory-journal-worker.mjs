// Runs only in the optional product pilot, off the audio/event-loop thread.
// SQLite is a single-owner local journal; it is not distributed coordination.
import { parentPort, workerData } from 'node:worker_threads';
import { DatabaseSync } from 'node:sqlite';
import { constants, closeSync, fstatSync, lstatSync, mkdirSync, openSync } from 'node:fs';
import { join } from 'node:path';

let db;
try {
  const dir=workerData.directory;
  mkdirSync(dir,{recursive:true,mode:0o700});
  const d=lstatSync(dir);
  if(!d.isDirectory()||d.isSymbolicLink()||(d.mode&0o077)!==0||
    (typeof process.getuid==='function'&&d.uid!==process.getuid()))throw new Error('unsafe directory');
  const file=join(dir,'journal.sqlite');
  let fd;
  try { fd=openSync(file,constants.O_CREAT|constants.O_EXCL|constants.O_RDWR|constants.O_NOFOLLOW,0o600); }
  catch(error) {
    if(error?.code!=='EEXIST')throw error;
    fd=openSync(file,constants.O_RDWR|constants.O_NOFOLLOW);
  }
  try {
    const f=fstatSync(fd);
    if(!f.isFile()||(f.mode&0o077)!==0||(typeof process.getuid==='function'&&f.uid!==process.getuid()))
      throw new Error('unsafe file');
  } finally { closeSync(fd); }
  db=new DatabaseSync(file,{timeout:0});
  db.exec(`PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; PRAGMA secure_delete=ON;
    PRAGMA locking_mode=EXCLUSIVE; BEGIN EXCLUSIVE; COMMIT;
    CREATE TABLE IF NOT EXISTS groups (
      group_id TEXT PRIMARY KEY, subject_key TEXT NOT NULL, owner_key TEXT NOT NULL, contact_key TEXT NOT NULL,
      base_key TEXT NOT NULL, source_rev INTEGER NOT NULL, part_count INTEGER NOT NULL, shape_hash TEXT NOT NULL,
      body_hash TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','blocked','complete')),
      payload TEXT, receipts TEXT NOT NULL, created_ms INTEGER NOT NULL, deadline_ms INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS subject_status ON groups(subject_key,status);
    CREATE UNIQUE INDEX IF NOT EXISTS source_revision ON groups(base_key,source_rev);`);
  const columns=db.prepare('PRAGMA table_info(groups)').all().map(column=>column.name);
  if(!['contact_key','base_key','source_rev','part_count','shape_hash'].every(column=>columns.includes(column)))
    throw new Error('unsupported schema');
  // Older experimental rows have no authenticated manifest. Never infer one from a new caller.
  for(const name of ['manager_key','source_ids','revocation','replaces_base','preference_receipt']){
    if(!columns.includes(name))db.exec(`ALTER TABLE groups ADD COLUMN ${name} TEXT`);
  }
  db.exec('CREATE UNIQUE INDEX IF NOT EXISTS replacement ON groups(replaces_base) WHERE replaces_base IS NOT NULL');
  const expire=()=>db.prepare("UPDATE groups SET status='blocked',payload=NULL WHERE status='pending' AND deadline_ms<=?").run(Date.now());
  const blocked=subject=>Boolean(db.prepare("SELECT 1 FROM groups WHERE subject_key=? AND status IN ('pending','blocked') AND revocation IS NULL LIMIT 1").get(subject));
  const affected=()=>db.prepare("SELECT DISTINCT subject_key FROM groups WHERE status IN ('pending','blocked') AND revocation IS NULL").all().map(row=>row.subject_key);
  const transaction=fn=>{
    db.exec('BEGIN IMMEDIATE');
    try {const value=fn();db.exec('COMMIT');return value;}
    catch(error){db.exec('ROLLBACK');throw error;}
  };
  const owned=(group,owner)=>{
    const row=db.prepare('SELECT * FROM groups WHERE group_id=? AND owner_key=?').get(group,owner);
    if(!row)throw new Error('unknown group');
    return row;
  };
  const operations={
    reserve({group,subject,owner,manager,contact,base,revision,shapeHash,bodyHash,parts,deadline,replaces}){
      return transaction(()=>{
        expire();
        let parent=null;
        if(replaces){
          const prior=db.prepare('SELECT * FROM groups WHERE group_id=? AND manager_key=?').get(replaces,manager);
          if(!prior?.revocation||prior.subject_key!==subject||prior.contact_key!==contact||prior.base_key===base)
            throw new Error('unconfirmed replacement');
          parent=prior.base_key;
        }
        const ids=JSON.stringify(parts.map(part=>part.sourceId));
        const old=db.prepare('SELECT * FROM groups WHERE group_id=?').get(group);
        if(old){
          if(old.manager_key!==manager||old.replaces_base!==parent||old.source_ids!==ids||old.owner_key!==owner||old.subject_key!==subject||old.contact_key!==contact||old.base_key!==base||
            old.source_rev!==revision||old.shape_hash!==shapeHash||old.body_hash!==bodyHash||old.status==='blocked')
            throw new Error('group mismatch');
          return {status:old.status,blocked:blocked(subject),deadline:old.deadline_ms};
        }
        const previous=db.prepare('SELECT * FROM groups WHERE base_key=? ORDER BY source_rev DESC LIMIT 1').get(base);
        if(revision===1?Boolean(previous):(!previous||previous.manager_key!==manager||previous.source_ids!==ids||previous.owner_key!==owner||previous.status!=='complete'||
          previous.source_rev!==revision-1||previous.part_count!==parts.length||previous.shape_hash!==shapeHash))
          throw new Error('invalid correction');
        if(db.prepare("SELECT COUNT(*) AS n FROM groups WHERE status IN ('pending','blocked') AND revocation IS NULL").get().n>=workerData.maxPending||
          db.prepare('SELECT COUNT(*) AS n FROM groups').get().n>=workerData.maxGroups)throw new Error('journal full');
        db.prepare(`INSERT INTO groups(group_id,subject_key,owner_key,contact_key,base_key,source_rev,part_count,shape_hash,body_hash,status,payload,receipts,created_ms,deadline_ms,manager_key,source_ids,replaces_base)
          VALUES(?,?,?,?,?,?,?,?,?,'pending',?,'[]',?,?,?,?,?)`).run(group,subject,owner,contact,base,revision,parts.length,shapeHash,
            bodyHash,JSON.stringify(parts),Date.now(),deadline,manager,ids,parent);
        return {status:'pending',blocked:true,deadline};
      });
    },
    beginRevoke({group,manager}){
      return transaction(()=>{
        const row=db.prepare('SELECT * FROM groups WHERE group_id=? AND manager_key=?').get(group,manager);
        if(!row?.source_ids)throw new Error('unverified source');
        const revisions=db.prepare('SELECT group_id,manager_key,source_ids FROM groups WHERE base_key=?').all(row.base_key);
        if(revisions.some(other=>other.manager_key!==manager||other.source_ids!==row.source_ids))
          throw new Error('inconsistent manifest');
        // Persist intent and erase payload before issuing a request, even on a previously complete group.
        db.prepare("UPDATE groups SET status='blocked',payload=NULL WHERE base_key=?").run(row.base_key);
        return {base:row.base_key,ids:JSON.parse(row.source_ids),groups:revisions.map(item=>item.group_id),
          receipt:row.revocation,blocked:blocked(row.subject_key)};
      });
    },
    finishRevoke({base,manager,receipt}){
      return transaction(()=>{
        const row=db.prepare('SELECT * FROM groups WHERE base_key=? AND manager_key=?').get(base,manager);
        if(!row||row.status!=='blocked'||!receipt||(row.revocation&&row.revocation!==receipt))
          throw new Error('unconfirmed revocation');
        db.prepare('UPDATE groups SET revocation=? WHERE base_key=? AND manager_key=?').run(receipt,base,manager);
        return {blocked:blocked(row.subject_key)};
      });
    },
    unresolved({manager,owner}){
      expire();
      return db.prepare(`SELECT group_id FROM groups WHERE manager_key=? AND (status='blocked' OR (status='pending' AND owner_key<>?))
        AND revocation IS NULL ORDER BY rowid LIMIT ?`).all(manager,owner,workerData.maxPending).map(r=>r.group_id);
    },
    load({group,owner}){
      expire();const row=owned(group,owner);
      if(row.status!=='pending'||row.payload===null)throw new Error('group not recoverable');
      const first=db.prepare("SELECT group_id FROM groups WHERE contact_key=? AND status IN ('pending','blocked') AND revocation IS NULL ORDER BY rowid LIMIT 1").get(row.contact_key);
      if(!first||first.group_id!==group)throw new Error('earlier group pending');
      return {parts:JSON.parse(row.payload),receipts:JSON.parse(row.receipts),deadline:row.deadline_ms};
    },
    receipt({group,owner,index,value}){
      return transaction(()=>{
        expire();const row=owned(group,owner);
        if(row.status!=='pending'||row.payload===null)throw new Error('group not recoverable');
        const parts=JSON.parse(row.payload),receipts=JSON.parse(row.receipts);
        if(!Number.isInteger(index)||index<0||index>=parts.length||
          value.source.rev!==parts[index].sourceRevision)throw new Error('invalid receipt');
        if(index>0&&!receipts[index-1])throw new Error('out of order');
        if(receipts[index]&&JSON.stringify(receipts[index])!==JSON.stringify(value))throw new Error('receipt mismatch');
        receipts[index]=value;
        db.prepare('UPDATE groups SET receipts=? WHERE group_id=?').run(JSON.stringify(receipts),group);
        return true;
      });
    },
    complete({group,owner,preference}){
      return transaction(()=>{
        expire();const row=owned(group,owner);
        if(row.status==='complete')return {blocked:blocked(row.subject_key)};
        if(row.status!=='pending'||row.payload===null)throw new Error('group not recoverable');
        const parts=JSON.parse(row.payload),receipts=JSON.parse(row.receipts);
        if(receipts.length!==parts.length||receipts.some(value=>!value))throw new Error('missing receipt');
        db.prepare("UPDATE groups SET status='complete',payload=NULL,preference_receipt=? WHERE group_id=?").run(preference??null,group);
        return {blocked:blocked(row.subject_key)};
      });
    },
    abandon({group,owner}){
      return transaction(()=>{
        const row=owned(group,owner);
        if(row.status==='pending')db.prepare("UPDATE groups SET status='blocked',payload=NULL WHERE group_id=?").run(group);
        return {blocked:blocked(row.subject_key)};
      });
    },
    status({group,owner}){
      expire();const row=owned(group,owner);
      return {status:row.revocation?'revoked':row.status,receipts:JSON.parse(row.receipts).length,blocked:blocked(row.subject_key)};
    },
    pending({owner}){
      expire();
      return db.prepare("SELECT group_id,status FROM groups WHERE owner_key=? AND status IN ('pending','blocked') AND revocation IS NULL ORDER BY created_ms,group_id LIMIT ?")
        .all(owner,workerData.maxPending).map(row=>({group:row.group_id,status:row.status}));
    },
    close(){db.close();db=undefined;return true;},
  };
  expire();
  // The original process may have exited with pending rows and no live admission watchers.
  const reaper=setInterval(()=>{try{expire();}catch{parentPort.postMessage({type:'failed'});}},1000);
  reaper.unref();
  parentPort.postMessage({type:'ready',blocked:affected()});
  parentPort.on('message',message=>{
    try {
      const operation=operations[message.op];
      if(!operation)throw new Error('unknown operation');
      const value=operation(message.args??{});
      parentPort.postMessage({id:message.id,ok:true,value});
      if(message.op==='close'){clearInterval(reaper);parentPort.close();}
    } catch { parentPort.postMessage({id:message.id,ok:false}); }
  });
} catch {
  try { db?.close(); } catch { /* the journal is unavailable */ }
  parentPort.postMessage({type:'failed'});
  parentPort.close();
}
