import {WebSocket} from 'ws'

// serverStops means received by the server; acknowledged means interrupted
// received by the client. Neither is a durable server receipt.
export function observeSockets(prototypes=[WebSocket.prototype]){
  const d={localStops:0,serverStops:0,acknowledged:0,lateBeforeServer:0,lateAfterServer:0,lateAfterAck:0,
    errors:0,deniedAbort:0,deniedTimeout:0,deniedOther:0}
  const stops=new Map(), restorers=[]
  function event(raw){
    if(typeof raw!=='string' && !Buffer.isBuffer(raw))return null
    const head=Buffer.isBuffer(raw)?raw.subarray(0,384).toString():raw.slice(0,384)
    const type=/"type":"course\.v2\.(stop|interrupted|audio|error)"/.exec(head)?.[1]
    const id=/"requestId":"([^"]+)"/.exec(head)?.[1]
    return type&&id?{type,id}:null
  }
  for(const proto of new Set(prototypes)){
    const send=proto.send, emit=proto.emit
    proto.send=function(raw,...args){
      if(!this._isServer){
        const e=event(raw)
        if(e?.type==='stop'&&!stops.has(e.id)){
          stops.set(e.id,{server:false,ack:false});d.localStops++
        }
      }
      return send.call(this,raw,...args)
    }
    proto.emit=function(name,...args){
      if(name==='message'){
        const e=event(args[0]), s=e&&stops.get(e.id)
        if(this._isServer && e?.type==='stop'&&s&&!s.server){s.server=true;d.serverStops++}
        if(!this._isServer&&s){
          if(e.type==='interrupted'&&!s.ack){s.ack=true;d.acknowledged++}
          if(e.type==='audio'){
            if(s.ack)d.lateAfterAck++
            else if(s.server)d.lateAfterServer++
            else d.lateBeforeServer++
          }
        }
        if(!this._isServer&&e?.type==='error')d.errors++
      }
      return emit.call(this,name,...args)
    }
    restorers.push(()=>{proto.send=send;proto.emit=emit})
  }
  return {diagnostics:d,restore(){for(const restore of restorers.reverse())restore();stops.clear()}}
}

// Observe the actual quota rejection without changing its reason or
// granting a lease. A signal may race with a timeout, so abort wins.
export function observeQuota(budget,diagnostics){
  const acquire=budget.acquire
  budget.acquire=function(request){
    return acquire.call(this,request).catch(error=>{
      if(request.signal.aborted)diagnostics.deniedAbort++
      else if(error?.name==='TtsBudgetError'&&error?.code==='queue_timeout')diagnostics.deniedTimeout++
      else diagnostics.deniedOther++
      throw error
    })
  }
  return ()=>{budget.acquire=acquire}
}
