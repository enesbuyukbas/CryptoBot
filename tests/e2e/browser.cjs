// Real Chrome + real local HTTP API. All external browser requests are intercepted.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {createRequire} = require('node:module');
const base = process.argv[2], output = process.argv[3];
assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
fs.mkdirSync(output, {recursive:true});
const delay = ms => new Promise(r=>setTimeout(r,ms));

(async()=> {
  const get = async query => {
    const r = await fetch(base + '/api/v1/signals/' + query);
    assert.equal(r.status,200);return r.json();
  };
  const history = await get('filtered?timeframe=15m&status=closed');
  assert.deepEqual(new Set(history.items.map(s=>s.contract.status)),new Set(['sl_hit','tp_hit','expired','ambiguous','superseded']));
  for (const item of history.items) assert.equal(Date.parse(item.contract.retentionUntil)-Date.parse(item.contract.endedAt),3*86400000);
  assert.equal(history.items.find(s=>s.symbol==='TESTUSDT').contract.status,'sl_hit');
  assert.equal((await get('top?timeframe=15m')).length,2);
  assert.equal((await get('legacy?timeframe=15m')).items[0].recordClass,'legacy_unverified');
  assert.equal((await fetch(base+'/api/v1/signals/filtered?timeframe=invalid')).status,400);
  assert.equal((await get('filtered?timeframe=15m&symbol=%5B%2E%2A%5D')).totalCount,0);
  const requireWeb=createRequire(path.resolve('frontend-service/frontend/package.json'));
  const Ajv=requireWeb('ajv'), formats=requireWeb('ajv-formats');
  const ajv=new Ajv({strict:false});formats(ajv);
  ajv.addSchema(JSON.parse(fs.readFileSync('contracts/signal-v1.schema.json','utf8')));
  const validate=ajv.compile(JSON.parse(fs.readFileSync('contracts/signal-response-v1.schema.json','utf8')));
  for(const item of history.items) assert.ok(validate(item),JSON.stringify(validate.errors));
  for(const item of (await get('legacy?timeframe=15m')).items) assert.ok(validate(item),JSON.stringify(validate.errors));
  const waiting = (await get('filtered?timeframe=15m&status=open&symbol=WAITUSDT')).items;
  assert.equal(waiting.length,2);
  assert.equal(waiting.filter(s=>s.isActionable).length,1);
  assert.ok(waiting.every(s=>s.contract.outcome===null && s.tpHit===null && s.slHit===null));
  fs.writeFileSync(path.join(output,'api-history.json'),JSON.stringify(history,null,2));

  const profile=fs.mkdtempSync(path.join(output,'chrome-'));
  const chrome=spawn(process.env.CHROME_BIN || 'C:/Program Files/Google/Chrome/Application/chrome.exe',[
    '--headless=new','--remote-debugging-port=0','--no-first-run','--no-default-browser-check',
    '--disable-background-networking','--disable-sync','--disable-component-update',
    '--host-resolver-rules=MAP * 127.0.0.1, EXCLUDE localhost',
    '--user-data-dir='+profile,'about:blank'],{stdio:'ignore',windowsHide:true});
  let ws;
  try {
    const portFile=path.join(profile,'DevToolsActivePort');
    for(let i=0;i<100&&!fs.existsSync(portFile);i++)await delay(100);
    const port=fs.readFileSync(portFile,'utf8').split('\n')[0];
    const target=await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`,{method:'PUT'})).json();
    ws=new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
    let id=0;const pending=new Map(),exceptions=[],external=[];
    const send=(method,params={})=>new Promise((resolve,reject)=>{
      const n=++id;pending.set(n,{resolve,reject});ws.send(JSON.stringify({id:n,method,params}));
    });
    ws.onmessage=({data})=>{
      const msg=JSON.parse(data);
      if(msg.id){const p=pending.get(msg.id);pending.delete(msg.id);msg.error?p.reject(new Error(JSON.stringify(msg.error))):p.resolve(msg.result);}
      if(msg.method==='Runtime.exceptionThrown')exceptions.push(msg.params.exceptionDetails);
      if(msg.method==='Fetch.requestPaused'){
        const {requestId,request}=msg.params;
        if(request.url.startsWith(base+'/'))send('Fetch.continueRequest',{requestId}).catch(e=>exceptions.push(e.message));
        else {
          external.push(request.url);
          const payload=request.url.startsWith('https://api.binance.com/api/v3/ticker/price')
            ? JSON.stringify([{symbol:'REPLACEDUSDT',price:'330'}]) : '[]';
          send('Fetch.fulfillRequest',{requestId,responseCode:200,responseHeaders:[
            {name:'Content-Type',value:'application/json'},{name:'Access-Control-Allow-Origin',value:'*'}],
            body:Buffer.from(payload).toString('base64')}).catch(e=>exceptions.push(e.message));
        }
      }
    };
    await send('Runtime.enable');await send('Page.enable');
    await send('Fetch.enable',{patterns:[{urlPattern:'*'}]});
    const evaluate=async expression=>{
      const result=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
      if(result.exceptionDetails)throw new Error(JSON.stringify(result.exceptionDetails));
      return result.result.value;
    };
    async function until(expression){
      for(let i=0;i<100;i++){if(await evaluate(expression))return;await delay(100);}
      throw new Error('Browser condition timed out: '+expression+'\n'+await evaluate('document.body.innerText'));
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1280,height:1000,deviceScaleFactor:1,mobile:false});
    await send('Page.navigate',{url:base+'/'});
    await until("document.querySelectorAll('.signal-tab-btn').length===2");
    await until("document.body.innerText.includes('Awaiting result') && document.body.innerText.includes('WAITUSDT')");
    await evaluate("document.querySelectorAll('.signal-tab-btn')[1].click()");
    await until("document.body.innerText.includes('TESTUSDT') && document.body.innerText.includes('SL Hit')");
    for(const label of ['Expired','Ambiguous','Superseded','Ended At'])
      assert.ok(await evaluate(`document.body.textContent.includes(${JSON.stringify(label)})`),label);
    assert.ok(!(await evaluate("document.body.innerText.includes('LEGACYUSDT')")));
    await evaluate("window.scrollTo({top:document.querySelector('tbody').getBoundingClientRect().top+scrollY-120,behavior:'instant'})");
    fs.writeFileSync(path.join(output,'desktop.png'),Buffer.from((await send('Page.captureScreenshot')).data,'base64'));
    await send('Emulation.setDeviceMetricsOverride',{width:375,height:900,deviceScaleFactor:1,mobile:false});
    await until("[...document.querySelectorAll('.signal-mobile-card')].some(e=>e.getBoundingClientRect().width>0)");
    // Responsive layout/animations may finish after the first card becomes visible.
    await until("document.documentElement.scrollWidth <= innerWidth + 1");
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),'mobile horizontal overflow');
    await evaluate("window.scrollTo({top:[...document.querySelectorAll('.signal-mobile-card')].find(e=>e.getBoundingClientRect().width>0).getBoundingClientRect().top+scrollY-80,behavior:'instant'})");
    fs.writeFileSync(path.join(output,'mobile.png'),Buffer.from((await send('Page.captureScreenshot')).data,'base64'));
    await evaluate("[...document.querySelectorAll('button')].find(e=>e.textContent.includes('Doğrulanmamış eski kayıtlar')).click()");
    await until("document.body.innerText.includes('LEGACYUSDT') && document.body.innerText.includes('Legacy · unverified')");
    assert.ok(!(await evaluate("document.body.innerText.includes('TESTUSDT')")));
    assert.equal(exceptions.length,0,JSON.stringify(exceptions));
    fs.writeFileSync(path.join(output,'browser-result.json'),JSON.stringify({status:'passed',externalRequestsMocked:external,exceptions},null,2));
    console.log('PASS real API schema/status/history + desktop/mobile Chrome + separate unverified legacy view');
  } finally {if(ws)ws.close();chrome.kill();}
})().catch(error=>{console.error(error);process.exitCode=1;});
