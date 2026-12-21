// A single local product owns this database. Never put passwords or session tokens here.
import { parentPort, workerData } from 'node:worker_threads';
import { DatabaseSync } from 'node:sqlite';
import { constants, closeSync, fstatSync, lstatSync, mkdirSync, openSync } from 'node:fs';
import { join } from 'node:path';

let db;
try {
  const directory=workerData.directory;
  mkdirSync(directory,{recursive:true,mode:0o700});
  const info=lstatSync(directory);
  if(!info.isDirectory()||info.isSymbolicLink()||(info.mode&0o077)!==0||
    (typeof process.getuid==='function'&&info.uid!==process.getuid()))throw new Error('unsafe account directory');
  const file=join(directory,'accounts.sqlite');
  let fd;
  try { fd=openSync(file,constants.O_CREAT|constants.O_EXCL|constants.O_RDWR|constants.O_NOFOLLOW,0o600); }
  catch(error) {if(error?.code!=='EEXIST')throw error;fd=openSync(file,constants.O_RDWR|constants.O_NOFOLLOW);}
  try {
    const entry=fstatSync(fd);
    if(!entry.isFile()||(entry.mode&0o077)!==0||(typeof process.getuid==='function'&&entry.uid!==process.getuid()))throw new Error('unsafe account file');
  } finally { closeSync(fd); }
  db=new DatabaseSync(file,{timeout:0});
  db.exec(`PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; PRAGMA secure_delete=ON;
    PRAGMA foreign_keys=ON; PRAGMA locking_mode=EXCLUSIVE; BEGIN EXCLUSIVE; COMMIT;
    CREATE TABLE IF NOT EXISTS accounts (
      id TEXT PRIMARY KEY, login TEXT NOT NULL UNIQUE, salt TEXT NOT NULL,
      password_hash TEXT NOT NULL, algorithm TEXT NOT NULL, created_ms INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions (
      token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
      created_ms INTEGER NOT NULL, last_seen_ms INTEGER NOT NULL, expires_ms INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires_ms);`);
  const transaction=fn=>{
    db.exec('BEGIN IMMEDIATE');
    try {const value=fn();db.exec('COMMIT');return value;}
    catch(error){db.exec('ROLLBACK');throw error;}
  };
  const insertSession=({tokenHash,accountId,now,expires,previousHash})=>{
    if(previousHash)db.prepare('DELETE FROM sessions WHERE token_hash=?').run(previousHash);
    db.prepare('DELETE FROM sessions WHERE expires_ms<=?').run(now);
    db.prepare('INSERT INTO sessions(token_hash,account_id,created_ms,last_seen_ms,expires_ms) VALUES(?,?,?,?,?)')
      .run(tokenHash,accountId,now,now,expires);
  };
  const operations={
    register(args){return transaction(()=>{
      if(db.prepare('SELECT 1 FROM accounts WHERE login=?').get(args.login))return false;
      db.prepare('INSERT INTO accounts(id,login,salt,password_hash,algorithm,created_ms) VALUES(?,?,?,?,?,?)')
        .run(args.accountId,args.login,args.salt,args.passwordHash,args.algorithm,args.now);
      insertSession(args);return true;
    });},
    find({login}){return db.prepare('SELECT id,login,salt,password_hash,algorithm FROM accounts WHERE login=?').get(login)??null;},
    login(args){return transaction(()=>{insertSession(args);return true;});},
    resolve({tokenHash,now,idleMs}){return transaction(()=>{
      const row=db.prepare(`SELECT sessions.account_id,accounts.login,sessions.expires_ms,sessions.last_seen_ms
        FROM sessions JOIN accounts ON accounts.id=sessions.account_id WHERE sessions.token_hash=?`).get(tokenHash);
      if(!row)return null;
      if(row.expires_ms<=now||row.last_seen_ms+idleMs<=now){
        db.prepare('DELETE FROM sessions WHERE token_hash=?').run(tokenHash);return null;
      }
      db.prepare('UPDATE sessions SET last_seen_ms=? WHERE token_hash=?').run(now,tokenHash);
      return {id:row.account_id,login:row.login,expires:row.expires_ms,lastSeen:now};
    });},
    revoke({tokenHash}){db.prepare('DELETE FROM sessions WHERE token_hash=?').run(tokenHash);return true;},
  };
  parentPort.on('message',({id,op,args})=>{
    try {if(!Object.hasOwn(operations,op))throw new Error('invalid operation');parentPort.postMessage({id,ok:true,value:operations[op](args)});}
    catch {parentPort.postMessage({id,ok:false});}
  });
  parentPort.postMessage({type:'ready'});
} catch {try{db?.close();}catch{}parentPort.postMessage({type:'failed'});}
