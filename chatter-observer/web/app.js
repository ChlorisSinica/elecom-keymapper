'use strict';
const $=id=>document.getElementById(id);
let token=location.hash.slice(1);
try {token=token||sessionStorage.getItem('chatter-token')||'';if(token)sessionStorage.setItem('chatter-token',token);} catch {}
history.replaceState(null,'',location.pathname);
let state=null,events=[],labels={},report=null,connected=false,polling=false,acting=false,closed=false;
let receipt=performance.now(),follow=true,endTime=0,span=3000,needAnalysis=true,analyzing=false,lastAnalysis=0,analysisRevision=0;
let plots=[],segments=[],lanes=[],hitPoints=[],plotDirty=true,lastDraw=0,deviceSignature='',controlSignature='',candidateSignature='',errorSignature='';
const buttonNames={LButton:'左クリック',RButton:'右クリック',MButton:'ホイール',XButton1:'戻る / X1',XButton2:'進む / X2',Wheel:'縦ホイール',HWheel:'横ホイール'};
const pretty=key=>buttonNames[key]||key;
function node(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
function notice(text){$('notice').textContent=text;$('notice').hidden=!text;}
function num(v){return v===null||v===undefined?'—':Number(v).toFixed(v<10?2:1);}
function timer(ms){ms=Math.max(0,ms);return String(Math.floor(ms/60000)).padStart(2,'0')+':'+String(Math.floor(ms/1000)%60).padStart(2,'0')+'.'+String(Math.floor(ms%1000)).padStart(3,'0');}
async function api(path,data){
 const response=await fetch(path,{method:data===undefined?'GET':'POST',headers:{'X-Chatter-Token':token,...(data===undefined?{}:{'Content-Type':'application/json'})},body:data===undefined?undefined:JSON.stringify(data),signal:AbortSignal.timeout(15000)});
 const result=await response.json();if(!response.ok)throw Error(result.error||'処理できませんでした。');return result;
}
async function act(fn){if(acting||closed)return;acting=true;controls();try{await fn();}catch(e){notice(e.message);}finally{acting=false;await poll();controls();}}
function controls(){
 const busy=Boolean(state?.recording),unavailable=!connected||acting||closed;
 $('start').disabled=unavailable||busy;$('stop').disabled=unavailable||!busy||['stopping','saving'].includes(state?.phase);
 for(const id of ['keyboard','scenario','delay','duration','note','demo','history-open','import-open','shutdown'])$(id).disabled=unavailable||busy;
 for(const id of ['csv','report','session-export'])$(id).disabled=unavailable||!events.length;
 $('freeze').disabled=!events.length;$('seek').disabled=!events.length;
 $('device').disabled=$('stream').value==='windows';
 $('connection').lastChild.textContent=connected?'このPCに接続':'接続できません';
}
function phaseText(){
 const phase=state?.phase||'idle';
 const names={idle:'記録を始めましょう',starting:'入力監視を登録中',armed:'まもなく記録開始',recording:'記録中',stopping:'記録を停止中',saving:'ログを保存中',stopped:'記録を保存しました',error:'記録状況を確認してください',demo:'デモ表示 · 疑似データ',review:'保存ログを確認中'};
 $('record-status').textContent=names[phase]||phase;
 $('status-dot').className='status-dot '+(phase==='recording'?'recording':phase==='armed'?'armed':'');
 const native=state?.native;
 let detail=phase==='idle'?'開始ボタンを押してから、入力を観測します。':phase==='demo'?'見方の確認用データです。実機の状態ではありません。':`${events.length.toLocaleString()}イベント · ${state?.metadata?.note||{single:'単発クリック',hold:'長押し・ドラッグ',rapid:'意図した連打・二度押し',normal:'普段の操作'}[state?.metadata?.scenario]||'保存ログ'}`;
 if(native&&state.recording)detail+=` · Windows ${native.mouse_hook?'登録済み':'未登録'} / Raw ${native.raw?'登録済み':'未登録'}`;
 $('record-detail').textContent=detail;
 $('storage').textContent=state?.folder?'保存先：'+state.folder:'記録終了時にsessionsフォルダーへ自動保存します。';
 const errorText=JSON.stringify([state?.errors,native?.errors,native?.dropped]);
 if(errorText!==errorSignature){errorSignature=errorText;const warnings=[...(state?.errors||[]),...(native?.errors||[])];if(warnings.length)notice([...new Set(warnings)].join('\n'));}
}
async function poll(){
 if(polling||closed)return;polling=true;
 try{
  const result=await api('/api/state?since='+(events.at(-1)?.id||0)+'&session='+encodeURIComponent(state?.session_id||''));
  const changed=result.session_id!==state?.session_id,phaseChanged=result.phase!==state?.phase;
  if(changed){events=[];report=null;candidateSignature='';follow=!['demo','review'].includes(result.phase);endTime=result.elapsed_ms;deviceSignature='';controlSignature='';$('device').value='all';$('control').value='all';}
  if(result.events.length){events.push(...result.events);plotDirty=true;needAnalysis=true;}
  if(changed||phaseChanged||JSON.stringify(result.labels)!==JSON.stringify(labels)){needAnalysis=true;plotDirty=true;}
  state=result;labels=result.labels;connected=true;receipt=performance.now();
  if(changed&&!follow)endTime=result.elapsed_ms;
  updateFilters();phaseText();controls();
 }catch(e){connected=false;notice('ローカルアプリに接続できません。起動URLを確認してください。\n'+e.message);controls();}
 finally{polling=false;}
 if(needAnalysis)await refreshAnalysis();
}
function replaceOptions(select,values,current){select.replaceChildren(...values.map(([value,label])=>{const n=node('option',label);n.value=value;return n;}));select.value=values.some(([v])=>v===current)?current:'all';}
function updateFilters(){
 const source=$('stream').value,devices=new Map();
 for(const event of events)if(event.stream===source)devices.set(event.device,event.device_label);
 const deviceValues=[['all','すべての入力機器'],...devices],signature=JSON.stringify([source,deviceValues]);
 if(signature!==deviceSignature){const old=$('device').value;replaceOptions($('device'),deviceValues,old);deviceSignature=signature;}
 const keys=[...new Set(events.filter(e=>e.stream===source&&($('device').value==='all'||e.device===$('device').value)).map(e=>e.control))];
 const controlValues=[['all','すべての入力'],...keys.sort().map(k=>[k,pretty(k)])],keySignature=JSON.stringify(controlValues);
 if(keySignature!==controlSignature){replaceOptions($('control'),controlValues,$('control').value);controlSignature=keySignature;}
 $('stream-note').textContent=source==='windows'?'Windows入力は機器を区別しません。Raw Inputとは別々に集計します。既存の入力抑止ソフトの影響を受ける場合があります。':'Raw Inputは入力のあった機器ごとに表示します。メーカーの処理より前の接点信号とは限らず、注入入力の識別情報もありません。';
 controls();
}
function selectedEvents(){return events.filter(e=>e.stream===$('stream').value&&($('device').value==='all'||e.device===$('device').value)&&($('control').value==='all'||e.control===$('control').value)&&($('injected').checked||!e.injected));}
function currentEnd(){
 if(!follow)return endTime;
 const elapsed=state?.elapsed_ms||0;
 return state?.phase==='recording'?elapsed+performance.now()-receipt:elapsed;
}
function range(){const end=Math.max(span,currentEnd());return {start:Math.max(0,end-span),end};}
function params(){
 const q=new URLSearchParams({threshold:$('threshold').value,stream:$('stream').value,device:$('device').value,control:$('control').value,injected:$('injected').checked?'1':'0'});
 if($('visible-only').checked){const r=range();q.set('start',r.start);q.set('end',r.end);}
 return q;
}
function invalidate(){analysisRevision++;needAnalysis=true;plotDirty=true;updateFilters();refreshAnalysis();}
async function refreshAnalysis(){
 if(analyzing||!connected||closed)return;analyzing=true;needAnalysis=false;
 const revision=analysisRevision;
 try{const data=await api('/api/analysis?'+params());if(revision===analysisRevision){report=data;renderAnalysis();plotDirty=true;}else needAnalysis=true;}
 catch(e){notice(e.message);}finally{analyzing=false;lastAnalysis=performance.now();}
}
function setMetric(id,value,unit){const target=$(id);target.replaceChildren(document.createTextNode(value),node('small',unit));}
function renderAnalysis(){
 if(!report)return;
 setMetric('total-down',report.totals.down.toLocaleString(),'回');setMetric('total-candidates',report.totals.candidates.toLocaleString(),'候補');setMetric('total-repeat',report.totals.repeat.toLocaleString(),'回');
 const gaps=report.rows.map(r=>r.gaps.minimum).filter(v=>v!==null);setMetric('minimum-gap',gaps.length?num(Math.min(...gaps)):'—','ms');
 $('summary-scope').textContent=$('visible-only').checked?'表示区間のみ':'全記録';
 const table=$('summary-rows');table.replaceChildren();
 for(const row of report.rows){const tr=node('tr'),name=node('td',pretty(row.control));name.append(node('small',row.device_label));name.title=row.device_label;if(row.kind==='wheel')name.append(node('small',row.wheel+' ホイールイベント'));tr.append(name);
  for(const value of row.kind==='wheel'?['—','—','—','—','—']:[row.down,row.up,row.candidates,num(row.gaps.minimum)+' ms',num(row.holds.median)+' ms'])tr.append(node('td',String(value)));
  if(row.candidates)tr.children[3].className='candidate-count';table.append(tr);
 }
 if(!report.rows.length){const tr=node('tr'),td=node('td','対象の入力がまだありません。','empty-cell');td.colSpan=6;tr.append(td);table.append(tr);}
 const held=report.rows.filter(r=>r.held_at_end).map(r=>pretty(r.control));
 $('anomalies').textContent=`対応するDownがないUp：${report.totals.orphan_up} ／ 重複Down：${report.totals.duplicate_down}`+(held.length?' ／ 解放未確認：'+held.join('、'):'')+($('visible-only').checked?'（区間外の押下は含みません）':'');
 drawHistogram();
 $('threshold-counts').replaceChildren(...[5,10,20,30,50,80,100].map(ms=>{const count=report.rows.reduce((n,r)=>n+r.thresholds.find(t=>t.ms===ms).count,0),n=node('span',ms+'ms以下');n.append(node('b',count+' 回'));return n;}));
 $('candidate-count').textContent=report.totals.candidates?`${report.totals.candidates}候補（最新${report.candidates.length}件）。拡大して、意図した操作と照合してください。`:'短い再押下・重複Downの候補はありません。入力がない場合も0になります。';
 const signature=JSON.stringify(report.candidates);
 if(signature!==candidateSignature){candidateSignature=signature;$('candidate-rows').replaceChildren();
  for(const event of [...report.candidates].reverse()){
   const tr=node('tr');tr.append(node('td',(event.t_ms/1000).toFixed(3)+' s'));
   const key=node('td',pretty(event.control));key.append(node('small',event.device_label));tr.append(key,node('td',num(event.gap_ms)+' ms'),node('td',num(event.dd_ms)+' ms'),node('td',event.reason));
   const classification=node('select');classification.setAttribute('aria-label',`${event.id}の候補を分類`);
   for(const [value,label]of [['unreviewed','未分類'],['suspected','チャタリング疑い'],['intentional','意図した入力']]){const op=node('option',label);op.value=value;classification.append(op);}
   classification.value=event.classification;classification.addEventListener('change',()=>act(async()=>{await api('/api/label',{id:event.id,value:classification.value});needAnalysis=true;}));
   const selectCell=node('td');selectCell.append(classification);const action=node('td'),button=node('button','拡大','secondary');button.dataset.eventId=event.id;
   button.addEventListener('click',()=>{follow=false;span=500;$('window').value='500';endTime=event.t_ms+span*.7;invalidate();drawTimeline();const lane=lanes.findIndex(l=>l.key===event.device+'|'+event.control);$('canvas-wrap').scrollTop=Math.max(0,30+lane*48-$('canvas-wrap').clientHeight/2);document.querySelector('.timeline-panel').scrollIntoView({block:'start',behavior:'instant'});});action.append(button);tr.append(selectCell,action);$('candidate-rows').append(tr);
  }
  if(!report.candidates.length){const tr=node('tr'),td=node('td','記録後、短い間隔の入力をここで確認できます。','empty-cell');td.colSpan=7;tr.append(td);$('candidate-rows').append(tr);}
 }
 $('recent-log').textContent=report.recent.map(e=>`${(e.t_ms/1000).toFixed(6).padStart(12)} s  ${e.control.padEnd(9)} ${e.action.padEnd(5)}  ${e.reason||''}${e.injected?' [注入]':''}${e.hold_ms!==null?' 保持 '+num(e.hold_ms)+'ms':''}${e.gap_ms!==null?' 再押下 '+num(e.gap_ms)+'ms':''}`).join('\n')||'対象の入力がまだありません。';
}
function preparePlot(){
 plots=[];segments=[];lanes=[];const laneMap=new Map(),held=new Map(),previous=new Map(),lastUp=new Map(),threshold=Number($('threshold').value);
 const source=selectedEvents();
 for(const e of source){
  const lane=e.device+'|'+e.control;
  if(!laneMap.has(lane)){laneMap.set(lane,lanes.length);lanes.push({key:lane,control:e.control,device:e.device_label});}
  const item={...e,lane:laneMap.get(lane),candidate:false,repeat:false,gap:null,dd:null,hold:null};
  if(e.action==='down'){
   if(held.has(lane)){item.repeat=e.kind==='key';item.candidate=e.kind==='button';}
   else{if(previous.has(lane))item.dd=e.t_ms-previous.get(lane);if(lastUp.has(lane)&&previous.has(lane))item.gap=e.t_ms-lastUp.get(lane);item.candidate=item.dd!==null&&item.dd<=threshold||item.gap!==null&&item.gap<=threshold;held.set(lane,item);previous.set(lane,e.t_ms);}
  }else if(e.action==='up'&&held.has(lane)){const start=held.get(lane);item.hold=e.t_ms-start.t_ms;segments.push({lane:item.lane,start:start.t_ms,end:e.t_ms});held.delete(lane);lastUp.set(lane,e.t_ms);}
  plots.push(item);
 }
 for(const item of held.values())segments.push({lane:item.lane,start:item.t_ms,end:null});
 if(!lanes.length)lanes=['LButton','RButton','MButton','XButton1','XButton2','F24'].map(key=>({control:key,device:'',key}));
 plotDirty=false;
}
function canvasSize(canvas,width,height){const dpr=Math.min(devicePixelRatio||1,2);if(canvas.width!==Math.round(width*dpr)||canvas.height!==Math.round(height*dpr)){canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);canvas.style.width=width+'px';canvas.style.height=height+'px';}const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);return ctx;}
function drawTimeline(){
 if(plotDirty)preparePlot();
 const width=Math.max(240,$('canvas-wrap').clientWidth-2),laneHeight=48,top=30,height=top+lanes.length*laneHeight+5,left=width<500?95:135,right=22,available=width-left-right;
 const ctx=canvasSize($('timeline'),width,height),r=range(),x=t=>left+(t-r.start)/span*available;
 ctx.clearRect(0,0,width,height);ctx.fillStyle='#fafbfe';ctx.fillRect(0,0,width,height);ctx.font='11px "Segoe UI", "Yu Gothic UI", sans-serif';ctx.textBaseline='middle';
 for(let i=0;i<=6;i++){const tick=r.start+span*i/6,px=x(tick);ctx.strokeStyle='#e8ebf3';ctx.beginPath();ctx.moveTo(px,top);ctx.lineTo(px,height);ctx.stroke();ctx.fillStyle='#99a2b3';ctx.textAlign='center';ctx.fillText((tick/1000).toFixed(span<=1000?3:1),px,13);}
 ctx.textAlign='left';
 lanes.forEach((lane,i)=>{const y=top+i*laneHeight;ctx.fillStyle=i%2?'#f6f8fc':'#fbfcff';ctx.fillRect(0,y,left-1,laneHeight);ctx.strokeStyle='#e9edf5';ctx.beginPath();ctx.moveTo(0,y+laneHeight);ctx.lineTo(width,y+laneHeight);ctx.stroke();ctx.fillStyle='#45536f';ctx.font='12px "Segoe UI", "Yu Gothic UI", sans-serif';ctx.fillText(pretty(lane.control),12,y+(state&&$('stream').value==='raw'?17:24),left-18);
  if($('stream').value==='raw'&&lane.device){ctx.font='9px "Segoe UI", "Yu Gothic UI", sans-serif';ctx.fillStyle='#929caf';ctx.fillText(lane.device,12,y+33,left-20);}});
 ctx.save();ctx.beginPath();ctx.rect(left,top,available,height-top);ctx.clip();
 for(const segment of segments){const finish=segment.end??currentEnd();if(finish<r.start||segment.start>r.end)continue;ctx.fillStyle='#dce5fa';ctx.fillRect(x(segment.start),top+segment.lane*laneHeight+19,Math.max(2,x(finish)-x(segment.start)),10);}
 hitPoints=[];
 for(const p of plots){if(p.t_ms<r.start||p.t_ms>r.end)continue;const px=x(p.t_ms),y=top+p.lane*laneHeight+24;hitPoints.push({x:px,y,event:p});
  if(p.action==='wheel'){ctx.strokeStyle='#8b9bb5';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(px,y-8);ctx.lineTo(px,y+8);ctx.moveTo(px-4,y+(p.delta>0?-3:3));ctx.lineTo(px,y+(p.delta>0?-8:8));ctx.lineTo(px+4,y+(p.delta>0?-3:3));ctx.stroke();continue;}
  const radius=p.repeat?3.5:6.5;ctx.beginPath();ctx.arc(px,y,radius,0,Math.PI*2);ctx.fillStyle=p.candidate?'#dda056':p.repeat?'#aab4ca':p.action==='down'?'#7188db':'#fff';ctx.strokeStyle=p.candidate?'#cc8638':p.action==='down'?'#657bd1':'#76aaa5';ctx.lineWidth=2;ctx.fill();ctx.stroke();
  if(p.candidate){ctx.strokeStyle='#e5b985';ctx.lineWidth=1;ctx.beginPath();ctx.arc(px,y,11,0,Math.PI*2);ctx.stroke();if(span<=1000&&p.gap!==null){ctx.font='10px "Segoe UI", sans-serif';ctx.fillStyle='#b67a39';ctx.fillText(num(p.gap)+' ms',px+10,y-13);}}
 }
 ctx.restore();const nowX=Math.min(width-right,Math.max(left,x(currentEnd())));ctx.strokeStyle='#c1cbdf';ctx.setLineDash([3,4]);ctx.beginPath();ctx.moveTo(nowX,top);ctx.lineTo(nowX,height);ctx.stroke();ctx.setLineDash([]);
 if(!sourceHasEvents()){ctx.fillStyle='#9fa9bd';ctx.font='12px "Segoe UI", "Yu Gothic UI", sans-serif';ctx.textAlign='center';ctx.fillText('記録した入力がここを流れます',left+available/2,top+2*laneHeight+24,available-15);}
 $('range-label').textContent=(r.start/1000).toFixed(3)+' – '+(r.end/1000).toFixed(3)+' s';
 const duration=Math.max(span,state?.elapsed_ms||0,events.at(-1)?.t_ms||0);$('seek').max=String(Math.ceil(duration));$('seek').value=String(Math.min(duration,r.end));
 $('freeze').textContent=follow?'表示を止める':'ライブに戻る';$('view-status').textContent=follow?'LIVE · 新しい入力は右端に現れ、左へ流れます。':state?.recording?'表示を固定中 · 入力の記録は続いています。':'時刻スライダーと表示幅で、記録を見直せます。';
}
function sourceHasEvents(){return plots.length>0;}
function drawHistogram(){
 if(!report)return;const canvas=$('histogram'),width=canvas.parentElement.clientWidth-44,height=144,ctx=canvasSize(canvas,Math.max(180,width),height),counts=report.histogram_labels.map((_,i)=>report.rows.reduce((n,r)=>n+r.histogram[i],0)),max=Math.max(1,...counts),bar=(Math.max(180,width)-10)/counts.length;
 ctx.clearRect(0,0,canvas.width,canvas.height);ctx.font='9px "Segoe UI", sans-serif';ctx.textAlign='center';
 counts.forEach((count,i)=>{const h=count/max*88,x=i*bar+5;ctx.fillStyle=i<4?'#d9b17b':'#aab9e3';ctx.fillRect(x,107-h,Math.max(3,bar-6),h||2);ctx.fillStyle='#7e899d';ctx.fillText(String(count),x+(bar-6)/2,99-h);ctx.save();ctx.translate(x+bar/2,124);ctx.rotate(-Math.PI/5);ctx.fillText(report.histogram_labels[i],0,0);ctx.restore();});
}
function animate(now){
 if(now-lastDraw>32){lastDraw=now;drawTimeline();$('timer').textContent=timer(state?.phase==='armed'?0:state?.phase==='recording'?state.elapsed_ms+now-receipt:state?.elapsed_ms||0);
  if(state?.phase==='armed')$('record-status').textContent=Math.max(0,Math.ceil((state.countdown_ms-(now-receipt))/1000))+'秒後に記録開始';
 }
 if(connected&&!analyzing&&now-lastAnalysis>1500&&state?.recording){needAnalysis=true;refreshAnalysis();}
 if(!closed)requestAnimationFrame(animate);
}
$('start').addEventListener('click',()=>act(async()=>{notice('');await api('/api/start',{keyboard:$('keyboard').value,scenario:$('scenario').value,delay:Number($('delay').value),duration:Number($('duration').value),note:$('note').value});}));
$('stop').addEventListener('click',()=>act(()=>api('/api/stop',{})));
$('demo').addEventListener('click',()=>act(async()=>{notice('');await api('/api/demo',{});}));
$('keyboard').addEventListener('change',()=>{$('scope-note').textContent=$('keyboard').value==='all'?'記録中は通常のキー名も保存します。文字列への変換は行いません。':$('keyboard').value==='none'?'キーボード入力は記録しません。':'通常の文字キーは記録しません。';});
for(const id of ['stream','device','control','injected','visible-only'])$(id).addEventListener('change',()=>{if(id==='stream'){$('device').value='all';$('control').value='all';}invalidate();});
$('threshold').addEventListener('input',()=>{$('threshold-value').textContent=$('threshold').value+' ms';invalidate();});
$('window').addEventListener('change',()=>{span=Number($('window').value);invalidate();});
$('freeze').addEventListener('click',()=>{if(follow)endTime=currentEnd();follow=!follow;invalidate();});
$('live').addEventListener('click',()=>{follow=true;invalidate();});
$('seek').addEventListener('input',()=>{follow=false;endTime=Number($('seek').value);invalidate();});
$('timeline').addEventListener('pointermove',event=>{const rect=$('timeline').getBoundingClientRect(),x=event.clientX-rect.left,y=event.clientY-rect.top;const hit=hitPoints.filter(p=>Math.abs(p.x-x)<10&&Math.abs(p.y-y)<14).sort((a,b)=>Math.abs(a.x-x)-Math.abs(b.x-x))[0];
 if(!hit){$('chart-tooltip').hidden=true;return;}const e=hit.event;$('chart-tooltip').textContent=`${pretty(e.control)} · ${e.action}${e.repeat?'（キーリピート）':''}\n${(e.t_ms/1000).toFixed(6)} s${e.gap!==null?'\nUp → Down '+num(e.gap)+' ms':''}${e.hold!==null?'\n保持 '+num(e.hold)+' ms':''}\n${e.device_label}`;
 $('chart-tooltip').style.left=Math.min(innerWidth-250,event.clientX+14)+'px';$('chart-tooltip').style.top=Math.max(5,event.clientY-100)+'px';$('chart-tooltip').hidden=false;
});
$('timeline').addEventListener('pointerleave',()=>{$('chart-tooltip').hidden=true;});
const pad=$('test-pad');pad.addEventListener('contextmenu',e=>e.preventDefault());pad.addEventListener('pointerdown',e=>{pad.classList.add('pressed');pad.setPointerCapture(e.pointerId);$('pad-state').textContent='押下中';});
for(const event of ['pointerup','pointercancel','lostpointercapture'])pad.addEventListener(event,()=>{pad.classList.remove('pressed');$('pad-state').textContent='TEST AREA';});
pad.addEventListener('keydown',e=>{if(!['Tab','Escape'].includes(e.key))e.preventDefault();$('pad-state').textContent=e.code||e.key;});pad.addEventListener('keyup',e=>{if(!['Tab','Escape'].includes(e.key))e.preventDefault();$('pad-state').textContent='TEST AREA';});pad.addEventListener('blur',()=>{$('pad-state').textContent='TEST AREA';});
async function download(kind){const q=params();q.set('format',kind);const response=await fetch('/api/export?'+q,{headers:{'X-Chatter-Token':token}});if(!response.ok)throw Error((await response.json()).error);const url=URL.createObjectURL(await response.blob()),link=node('a');link.href=url;link.download={csv:'intervals.csv',session:'session.json',report:'ahk-chatter-study.json'}[kind];document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
for(const [id,kind]of [['csv','csv'],['report','report'],['session-export','session']])$(id).addEventListener('click',()=>act(()=>download(kind)));
$('import-open').addEventListener('click',()=>$('import-file').click());$('import-file').addEventListener('change',()=>act(async()=>{const file=$('import-file').files[0];if(!file)return;if(file.size>32*1024*1024)throw Error('32MB以下のsession.jsonを選んでください。');await api('/api/import',JSON.parse(await file.text()));$('import-file').value='';notice('ログを読み込みました。記録の再生・集計を行えます。');}));
$('history-open').addEventListener('click',()=>act(async()=>{const rows=await api('/api/history');$('history-list').replaceChildren();for(const row of rows){const wrap=node('div',undefined,'history-row'),info=node('div');info.append(node('strong',row.id),node('p',(row.metadata.total||0)+'イベント · '+(row.metadata.note||row.metadata.scenario)));const open=node('button','開く','secondary');open.addEventListener('click',()=>act(async()=>{await api('/api/load',{id:row.id});$('history-dialog').close();}));wrap.append(info,open);$('history-list').append(wrap);}if(!rows.length)$('history-list').append(node('p','保存した記録はまだありません。','muted'));$('history-dialog').showModal();}));
$('history-close').addEventListener('click',()=>$('history-dialog').close());
$('shutdown').addEventListener('click',()=>act(async()=>{await api('/api/shutdown',{});closed=true;connected=false;notice('アプリを終了しました。このタブを閉じてください。');}));
new ResizeObserver(()=>{plotDirty=true;drawHistogram();}).observe($('canvas-wrap'));
controls();poll();setInterval(poll,300);requestAnimationFrame(animate);
