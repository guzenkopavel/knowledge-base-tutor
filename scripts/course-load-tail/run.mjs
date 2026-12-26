import {readFileSync,lstatSync,realpathSync,openSync,writeFileSync,fsyncSync,closeSync,existsSync} from 'node:fs'
import {createHash} from 'node:crypto'
import {homedir} from 'node:os'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {loadRuntime,exercise} from '../course-load/runtime.mjs'
import {observeSockets,observeQuota} from './observe.mjs'

const sha=b=>createHash('sha256').update(b).digest('hex')
function privateFile(path){
  const st=lstatSync(path)
  if(!st.isFile()||st.uid!==process.getuid()||(st.mode&0o077)||realpathSync(path)!==path)
    throw Error('Unsafe file')
  return readFileSync(path)
}
try{
  if(process.env.COURSE_TAIL_LIVE!=='1'||process.argv.length!==2)throw Error('Approval required')
  const index=Number(process.env.COURSE_TAIL_INDEX), approval=process.env.COURSE_TAIL_APPROVAL
  if(!Number.isInteger(index)||index<17||index>21||!/^[a-f0-9]{64}$/.test(approval??''))throw Error('Invalid approval')
  const base=join(homedir(),'.local/share/persea-tts-pilot/ll5/load-tail1'), dir=join(base,'group-'+index)
  const st=lstatSync(dir)
  if(!st.isDirectory()||st.uid!==process.getuid()||(st.mode&0o777)!==0o700||realpathSync(dir)!==dir)throw Error('Unsafe group')
  const raw=privateFile(join(dir,'manifest.json')), claim=JSON.parse(privateFile(join(dir,'started')))
  if(sha(raw)!==approval||claim.approval!==approval||claim.parent!==process.ppid||existsSync(join(base,'quarantine')))
    throw Error('Not claimed')
  const manifest=JSON.parse(raw), plan=privateFile(join(base,'plan.json'))
  if(manifest.row.index!==index||sha(plan)!==manifest.planSha||
    sha(privateFile(join(dir,'pilot.json')))!==manifest.configSha||
    JSON.stringify(JSON.parse(plan).rows.find(r=>r.index===index))!==JSON.stringify(manifest.row))
    throw Error('Changed group')
  const root=fileURLToPath(new URL('../../',import.meta.url)).replace(/\/$/,'')
  const source=manifest.row.arm==='A'?join(homedir(),'.local/share/persea-tts-pilot/ll5/baseline-parity'):root
  if(!['A','D'].includes(manifest.row.arm))throw Error('Invalid arm')
  const fd=openSync(join(dir,'child.claim'),'wx',0o600)
  try{writeFileSync(fd,approval);fsyncSync(fd)}finally{closeSync(fd)}
  const watchdog=setInterval(()=>{if(process.ppid!==claim.parent)process.exit(1)},100)
  watchdog.unref()
  const observer=observeSockets()
  let restoreQuota=()=>{}
  try{
    const runtime=await loadRuntime(source)
    restoreQuota=observeQuota(runtime.sharedTtsBudget,observer.diagnostics)
    const owner=await runtime.pilotOwner(dir,'api')
    const result=await exercise(runtime,manifest.row,owner)
    process.stdout.write(JSON.stringify({result,diagnostics:observer.diagnostics})+'\n')
  }finally{restoreQuota();observer.restore();clearInterval(watchdog)}
}catch{process.exitCode=1}
