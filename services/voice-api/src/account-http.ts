import type { IncomingMessage, ServerResponse } from 'node:http';
import { AccountError, Accounts } from './accounts.ts';
import type { Config } from './config.ts';

const messages:Record<AccountError['code'],string>={
  invalid:'Проверьте правила логина и пароля.',
  credentials:'Неверный логин или пароль.',
  taken:'Этот логин уже занят. Если это ваш аккаунт, войдите с прежним паролем.',
  limited:'Слишком много попыток. Попробуйте немного позже.',
  unavailable:'Вход временно недоступен. Попробуйте позже.',
};
function json(res:ServerResponse,status:number,value:unknown){
  res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify(value));
}
async function body(request:IncomingMessage):Promise<{login:string;password:string}>{
  if(request.headers['content-type']?.split(';')[0].trim().toLowerCase()!=='application/json')throw new AccountError('invalid');
  let length=0;const chunks:Buffer[]=[];
  for await(const data of request){
    const chunk=Buffer.from(data);length+=chunk.length;
    if(length>4096)throw new AccountError('invalid');chunks.push(chunk);
  }
  let value:unknown;try{value=JSON.parse(Buffer.concat(chunks).toString('utf8'));}catch{throw new AccountError('invalid');}
  if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join(',')!=='login,password'||
    typeof (value as Record<string,unknown>).login!=='string'||typeof (value as Record<string,unknown>).password!=='string')throw new AccountError('invalid');
  return value as {login:string;password:string};
}

/** Returns true only for the first-party account API. Other endpoints keep their original admission rules. */
export async function accountHttp(req:IncomingMessage,res:ServerResponse,path:string,config:Config,accounts:Accounts,
  originAllowed:(origin:string|undefined)=>boolean):Promise<boolean>{
  if(!path.startsWith('/api/auth/'))return false;
  const secure=Boolean(config.PUBLIC_ORIGIN);
  const memory=config.VOICE_PERSONAL_MEMORY==='1'?'enabled':'disabled';
  try{
    if(path==='/api/auth/session'&&req.method==='GET'){
      const session=await accounts.status(req);
      json(res,200,{mode:'password',authenticated:Boolean(session),login:session?.login??null,expiresAt:session?.expiresAt??null,memory});return true;
    }
    if(!['/api/auth/login','/api/auth/register','/api/auth/logout'].includes(path)){json(res,404,{error:'Не найдено.'});return true;}
    if(req.method!=='POST'){res.setHeader('Allow','POST');json(res,405,{error:'Неверный метод.'});return true;}
    if(!originAllowed(req.headers.origin)){json(res,403,{error:'Запрос отклонён.'});return true;}
    if(path==='/api/auth/logout'){
      try{await accounts.logout(req);}finally{res.setHeader('Set-Cookie',accounts.clearCookie(secure));}
      json(res,200,{ok:true});return true;
    }
    const input=await body(req);
    const result=path==='/api/auth/register'?await accounts.register(input.login,input.password,req):await accounts.login(input.login,input.password,req);
    res.setHeader('Set-Cookie',accounts.cookie(result.token,secure));
    json(res,200,{ok:true,login:result.login,memory});return true;
  }catch(error){
    const code=error instanceof AccountError?error.code:'unavailable';
    const status=code==='invalid'?400:code==='credentials'?401:code==='taken'?409:code==='limited'?429:503;
    json(res,status,{error:messages[code]});return true;
  }
}
