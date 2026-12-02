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
  const spot = await get('filtered?timeframe=15m&status=open');
  const future = await get('filtered?timeframe=15m&status=open&market=usdt_perpetual');
  assert.equal(spot.items.length,1); assert.equal(future.items.length,1);
  assert.equal(spot.items[0].contract.market,'spot');
  assert.equal(future.items[0].contract.market,'usdt_perpetual');
  assert.notEqual(spot.items[0].contract.entry.price,future.items[0].contract.entry.price);
  assert.equal((await get('filtered?timeframe=15m&status=closed')).totalCount,0);
  const closed=await get('filtered?timeframe=15m&status=closed&market=usdt_perpetual');
  assert.equal(closed.items.length,2);
  assert.deepEqual(new Set(closed.items.map(s=>s.contract.status)),new Set(['sl_hit','tp_hit']));
  for(const market of ['spot','usdt_perpetual']) {
    const top=await get('top?timeframe=15m&market='+market);
    assert.equal(top.length,1); assert.equal(top[0].contract.market,market);
  }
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
            ? JSON.stringify([{symbol:'TESTUSDT',price:'111'}])
            : request.url.startsWith('https://fapi.binance.com/fapi/v2/ticker/price')
              ? JSON.stringify([{symbol:'TESTUSDT',price:'222'}]) : '[]';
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
    await until("document.querySelector('tbody')?.innerText.includes('111.00000')");
    assert.equal(await evaluate("document.querySelector('.market-selector button.active').innerText"),'Spot');
    await evaluate("document.querySelectorAll('.market-selector button')[1].click()");
    await until("document.querySelector('tbody')?.innerText.includes('222.00000')");
    assert.ok(!(await evaluate("document.querySelector('tbody').innerText.includes('111.00000')")));
    await evaluate("document.querySelectorAll('.signal-tab-btn')[1].click()");
    await until("document.querySelector('tbody')?.innerText.includes('CLOSEDUSDT')");
    await evaluate("document.querySelector('.market-selector').scrollIntoView()");
    fs.writeFileSync(path.join(output,'desktop.png'),Buffer.from((await send('Page.captureScreenshot')).data,'base64'));
    await send('Emulation.setDeviceMetricsOverride',{width:375,height:900,deviceScaleFactor:1,mobile:false});
    await until("document.documentElement.scrollWidth <= innerWidth + 1");
    await evaluate("document.querySelectorAll('.signal-tab-btn')[0].click()");
    await until("[...document.querySelectorAll('.signal-mobile-card')].some(e=>e.getBoundingClientRect().width>0 && e.innerText.includes('222.00000'))");
    await evaluate("document.querySelectorAll('.market-selector button')[0].click()");
    await until("[...document.querySelectorAll('.signal-mobile-card')].some(e=>e.getBoundingClientRect().width>0 && e.innerText.includes('111.00000'))");
    await evaluate("document.querySelector('.market-selector').scrollIntoView()");
    fs.writeFileSync(path.join(output,'mobile.png'),Buffer.from((await send('Page.captureScreenshot')).data,'base64'));
    assert.equal(exceptions.length,0,JSON.stringify(exceptions));
    fs.writeFileSync(path.join(output,'browser-result.json'),JSON.stringify({status:'passed',externalRequestsMocked:external,exceptions},null,2));
    console.log('PASS real API market isolation + desktop/mobile Chrome price and market switching');
  } finally {if(ws)ws.close();chrome.kill();}
})().catch(error=>{console.error(error);process.exitCode=1;});
