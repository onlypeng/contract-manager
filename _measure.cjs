const { spawn } = require("node:child_process");
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const PORT = 9339;
const profile = `C:/Users/yuanlupeng/AppData/Local/Temp/edge-cdp-${Date.now()}`;
(async()=>{
  const edge=spawn(EDGE,["--headless=new","--disable-gpu",`--remote-debugging-port=${PORT}`,`--user-data-dir=${profile}`,"--no-first-run","about:blank"],{stdio:"ignore"});
  let targets; for(let i=0;i<60;i++){try{targets=await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); if(targets.length) break;}catch{} await new Promise(r=>setTimeout(r,500));}
  const page=targets.find(t=>t.type==="page"); const ws=new WebSocket(page.webSocketDebuggerUrl); await new Promise(r=>ws.onopen=r);
  let id=0; const pending=new Map(); ws.onmessage=ev=>{const m=JSON.parse(ev.data); if(m.id&&pending.has(m.id)){pending.get(m.id)(m);pending.delete(m.id);}};
  const send=(m,p={})=>new Promise(res=>{const mid=++id;pending.set(mid,res);ws.send(JSON.stringify({id:mid,method:m,params:p}));});
  const sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const evalv=async e=>{const r=await send("Runtime.evaluate",{expression:e,returnByValue:true});return r.result?.result?.value;};
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride",{width:1280,height:820,deviceScaleFactor:1,mobile:false});
  await send("Page.navigate",{url:"http://127.0.0.1:8000/login"}); await sleep(1200);
  const login=await fetch("http://127.0.0.1:8000/api/auth/login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({username:"admin",password:"Admin@123"})}).then(r=>r.json());
  await evalv(`localStorage.setItem("cm_token", ${JSON.stringify(login.data.token)}); sessionStorage.removeItem("cm_open_tabs");`);
  await send("Page.navigate",{url:"http://127.0.0.1:8000/"}); await sleep(3200);
  const probe = `JSON.stringify((()=>{const tl=document.querySelector('.aside-toggle'); const ti=tl.querySelector('.el-icon'); const mi=document.querySelector('.app-menu .el-menu-item'); const mic=mi.querySelector('.el-icon'); const menu=document.querySelector('.app-menu'); const box=e=>{const r=e.getBoundingClientRect();return [Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height)]}; return {aside:box(document.querySelector('.app-aside')), toggle:box(tl), toggleIcon:box(ti), menuBox:box(menu), item:box(mi), itemIcon:box(mic), itemPad:getComputedStyle(mi).paddingLeft, menuPad:getComputedStyle(menu).paddingLeft, iconMargin:getComputedStyle(mic).marginRight, togglePad:getComputedStyle(tl).paddingLeft};})())`;
  console.log("expanded:", await evalv(probe));
  await evalv(`document.querySelector('.aside-toggle').click()`); await sleep(600);
  console.log("collapsed:", await evalv(probe));
  ws.close(); edge.kill();
})();
