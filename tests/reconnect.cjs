// Exercise the production dashboard script with a dropped SSE connection.
const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const script=fs.readFileSync('app/dashboard.html','utf8').split('<script>')[1].split('</script>')[0];
const nodes={}, requests=[];
const element=id=>nodes[id]??={value:''};
const timers=new Map();
const context={
 document:{getElementById:element},AbortController,TextDecoder,
 setInterval(){}, setTimeout(fn,ms){timers.set(fn,ms);return fn},clearTimeout(fn){timers.delete(fn)},
 fetch:async(url,opts)=>{
   if(url==='/health')return Response.json({status:'ok',queue_depth:0});
   requests.push(opts.headers);
   if(requests.length===1)return new Response('id: 41\ndata: {"status":"READY","eta_seconds":null}\n\n');
   if(requests.length===2)throw Error('network error');
   if(requests.length===3)return new Response('id: 42\r\ndata: {"status":"PICKED_UP","eta_seconds":100}\r\n\r\n');
   return new Response('',{status:401});
 }
};
vm.runInNewContext(script,context);
const settle=()=>new Promise(resolve=>setImmediate(resolve));
async function advance(ms){
 const timer=Array.from(timers.keys()).find(fn=>timers.get(fn)===ms);
 assert.ok(timer);timers.delete(timer);timer();await settle();
}
(async()=>{
 nodes.oid={value:'demo'};nodes.token={value:'test'};
 nodes.track.onclick();await settle();
 assert.equal(nodes.orderStatus.textContent,'READY');
 await advance(1000);await advance(2000);
 assert.equal(requests[2]['Last-Event-ID'],'41');
 assert.equal(nodes.orderStatus.textContent,'PICKED_UP');
 nodes.stop.onclick();await advance(1000);
 assert.equal(requests.length,3);
 nodes.track.onclick();await settle();
 assert.equal(nodes.stream.textContent,'Disconnected');
 assert.equal(timers.size,0);
 console.log('PASS reconnect, cursor, backoff, manual disconnect and auth failure');
})().catch(e=>{console.error(e);process.exitCode=1});
