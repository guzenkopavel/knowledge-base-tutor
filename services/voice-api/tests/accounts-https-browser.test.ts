import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { request as httpRequest } from 'node:http';
import { createServer as createHttpsServer, request as httpsRequest } from 'node:https';
import { createRequire } from 'node:module';
import { connect } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { Accounts } from '../src/accounts.ts';
import { readConfig } from '../src/config.ts';
import { createVoiceServer } from '../src/index.ts';

// Test-only reverse proxy. The real deployment needs its own TLS termination
// and must forward Origin and WebSocket upgrades while fixing the upstream Host.
test('password sessions and WebSocket work through an HTTPS proxy',
  {skip:!process.env.PLAYWRIGHT_PATH,timeout:45_000},async t=>{
  const root=fileURLToPath(new URL('../../../',import.meta.url));
  const directory=await mkdtemp(join(tmpdir(),'voice-accounts-https-'));
  const cleanup:Array<()=>Promise<unknown>>=[];
  t.after(async()=>{try{for(const close of cleanup.reverse())await close();}finally{await rm(directory,{recursive:true,force:true});}});
  const key=join(directory,'key.pem'),cert=join(directory,'cert.pem');
  try{
    execFileSync('openssl',['req','-x509','-newkey','rsa:2048','-sha256','-nodes',
      '-keyout',key,'-out',cert,'-days','1','-subj','/CN=localhost'],{stdio:'ignore'});
  }catch{t.skip('openssl is required for the local HTTPS fixture');return;}
  const accountDirectory=join(directory,'accounts');
  const accounts=await Accounts.open(accountDirectory,['liora']);
  cleanup.push(()=>accounts.close());
  const config=readConfig({VOICE_AUTH_MODE:'password',VOICE_ACCOUNT_DIR:accountDirectory,
    VOICE_PROJECT_CONFIG:resolve(root,'projects/voice-demo/project.json'),PUBLIC_ORIGIN:'https://127.0.0.1',
    VOICE_ENGINE:'legacy',WAITING_PHRASES_MODE:'off'});
  const api=createVoiceServer(config,{engine:'legacy',ready:true,model:null,error:null},{accounts,
    staticRoot:resolve(root,'apps/voice-web/dist'),
    callDependencies:{llm:{async chat(){return {role:'assistant',content:'Тестовый ответ.'};}}}});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  cleanup.push(()=>api.close());
  const address=api.server.address();assert.ok(address&&typeof address==='object');config.PORT=address.port;
  const upstreamHost=`127.0.0.1:${address.port}`;
  const proxy=createHttpsServer({key:await readFile(key),cert:await readFile(cert)},(req,res)=>{
    const upstream=httpRequest({host:'127.0.0.1',port:address.port,path:req.url,method:req.method,
      headers:{...req.headers,host:upstreamHost}},reply=>{
      res.writeHead(reply.statusCode??502,reply.headers);reply.pipe(res);
    });
    upstream.on('error',()=>{if(!res.headersSent)res.writeHead(502);res.end();});req.pipe(upstream);
  });
  proxy.on('upgrade',(req,socket,head)=>{
    const upstream=connect(address.port,'127.0.0.1');
    upstream.once('connect',()=>{
      const headers:string[]=[];
      for(let i=0;i<req.rawHeaders.length;i+=2){
        const name=req.rawHeaders[i]!,value=name.toLowerCase()==='host'?upstreamHost:req.rawHeaders[i+1]!;
        headers.push(`${name}: ${value}`);
      }
      upstream.write(`${req.method} ${req.url} HTTP/${req.httpVersion}\r\n${headers.join('\r\n')}\r\n\r\n`);
      if(head.length)upstream.write(head);
      socket.pipe(upstream).pipe(socket);
    });
    upstream.on('error',()=>socket.destroy());socket.on('error',()=>upstream.destroy());
  });
  proxy.listen(0,'127.0.0.1');await once(proxy,'listening');
  cleanup.push(()=>new Promise<void>(done=>proxy.close(()=>done())));
  const proxyAddress=proxy.address();assert.ok(proxyAddress&&typeof proxyAddress==='object');
  config.PUBLIC_ORIGIN=`https://127.0.0.1:${proxyAddress.port}`;
  const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH!);
  const browser=await chromium.launch({channel:'chrome',headless:true});
  cleanup.push(()=>browser.close());
  const first=await browser.newContext({ignoreHTTPSErrors:true}),second=await browser.newContext({ignoreHTTPSErrors:true});
  first.setDefaultTimeout(5000);second.setDefaultTimeout(5000);
  const page=await first.newPage();await page.goto(config.PUBLIC_ORIGIN);
  await page.getByRole('button',{name:'Создать аккаунт'}).click();
  await page.getByLabel('Логин').fill('alice');await page.getByLabel('Пароль').fill('synthetic-password-one');
  await page.getByRole('button',{name:'Создать аккаунт',exact:true}).click();
  await page.locator('.account-bar').getByText('alice').waitFor();
  const cookie=(await first.cookies()).find((item:{name:string})=>item.name==='voice_session');
  assert.ok(cookie?.secure&&cookie.httpOnly&&cookie.sameSite==='Strict');

  const refused=await new Promise<number>((resolve,reject)=>{
    const request=httpsRequest(config.PUBLIC_ORIGIN+'/api/auth/logout',{method:'POST',rejectUnauthorized:false,
      headers:{Origin:'https://other.example',Cookie:`voice_session=${cookie.value}`}},response=>{
      response.resume();resolve(response.statusCode??0);
    });
    request.on('error',reject);request.end();
  });
  assert.equal(refused,403);
  const other=await second.newPage();await other.goto(config.PUBLIC_ORIGIN);
  await other.getByLabel('Логин').fill('alice');await other.getByLabel('Пароль').fill('synthetic-password-one');
  await other.getByRole('button',{name:'Войти',exact:true}).click();
  await other.locator('.account-bar').getByText('alice').waitFor();
  await page.getByRole('button',{name:'Написать'}).click();
  await page.getByLabel('Сообщение').fill('Сообщение через защищённый прокси');
  await page.getByRole('button',{name:'Отправить'}).click();
  await page.getByText('Сообщение через защищённый прокси').waitFor();
  await page.getByRole('button',{name:'Выйти'}).click();
  await page.getByRole('heading',{name:'Войти в Голос'}).waitFor();
  assert.equal(await other.locator('.account-bar').getByText('alice').count(),1);
});
