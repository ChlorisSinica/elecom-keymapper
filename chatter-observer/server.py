"""Local browser service for recording and reviewing input chatter."""
import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
from pathlib import Path
import queue
import re
import secrets
import threading
import time
from urllib.parse import urlsplit, parse_qs
from urllib.request import Request, urlopen
import uuid
import webbrowser

from analysis import analyze, demo_session, validate_import

ROOT=Path(__file__).resolve().parent


def write_json(path, data):
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    temp.replace(path)


class Application:
    def __init__(self, root=ROOT):
        self.root=Path(root);self.sessions=self.root/'sessions';self.sessions.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock();self.worker=None;self.native=None;self.stop_requested=threading.Event()
        self.events=[];self.labels={};self.metadata={};self.session_id=None;self.folder=None
        self.phase='idle';self.arm_ns=0;self.end_ms=0;self.stop_ns=None;self.errors=[];self.closing=False

    def busy(self):return bool(self.worker and self.worker.is_alive())

    def snapshot(self):
        with self.lock:
            metadata=deepcopy(self.metadata)
            metadata.update(duration_ms=self.elapsed(),total=len(self.events))
            return dict(format='chatter-observer-v1',metadata=metadata,events=list(self.events),labels=dict(self.labels))

    def elapsed(self):
        if self.busy() and self.arm_ns and self.phase not in ('saving','stopped','error'):
            return max(0,((self.stop_ns or time.perf_counter_ns())-self.arm_ns)/1e6)
        return self.end_ms

    def state(self, since=0, session=None):
        with self.lock:
            fresh=session!=self.session_id
            status=deepcopy(self.native.status) if self.native else None
            return dict(session_id=self.session_id,phase=self.phase,recording=self.busy(),
                        elapsed_ms=self.elapsed(),countdown_ms=max(0,(self.arm_ns-time.perf_counter_ns())/1e6) if self.phase=='armed' else 0,
                        events=list(self.events) if fresh else [e for e in self.events if e['id']>since],
                        total=len(self.events),last_id=self.events[-1]['id'] if self.events else 0,
                        metadata=deepcopy(self.metadata),labels=dict(self.labels),errors=list(self.errors),
                        native=status,folder=str(self.folder) if self.folder else None,closing=self.closing)

    def start(self, options):
        keyboard=options.get('keyboard','fkeys')
        duration=options.get('duration',120);delay=options.get('delay',3)
        if keyboard not in ('none','fkeys','all') or type(duration) is not int or not 10<=duration<=600 or type(delay) is not int or not 0<=delay<=10:
            raise ValueError('記録時間・入力範囲が不正です。')
        scenario=options.get('scenario','single');note=options.get('note','')
        if scenario not in ('single','hold','rapid','normal') or not isinstance(note,str) or len(note)>500:
            raise ValueError('テスト内容・メモが不正です。')
        with self.lock:
            if self.busy() or self.closing:raise ValueError('記録を停止してから操作してください。')
            self.session_id=datetime.now().strftime('%Y%m%d-%H%M%S-')+uuid.uuid4().hex[:8]
            self.folder=self.sessions/self.session_id;self.folder.mkdir()
            self.events=[];self.labels={};self.errors=[];self.native=None;self.end_ms=0;self.arm_ns=0;self.stop_ns=None
            self.metadata=dict(started_utc=datetime.now(timezone.utc).isoformat(),scenario=scenario,note=note,
                               keyboard=keyboard,duration_limit_seconds=duration,delay_seconds=delay,
                               timestamp='Host receipt time: time.perf_counter_ns()',input_suppression=False,input_injection=False,
                               status='starting',total=0)
            write_json(self.folder/'meta.json',self.metadata)
            self.phase='starting';self.stop_requested.clear()
            self.worker=threading.Thread(target=self.record,args=(keyboard,duration,delay),name='ChatterSessionWriter',daemon=False)
            self.worker.start()
            return dict(started=True,session_id=self.session_id)

    def record(self, keyboard, duration, delay):
        from capture import NativeCapture
        output=queue.Queue(maxsize=50000)
        native=NativeCapture(output,keyboard)
        with self.lock:self.native=native
        try:
            native.start()
            if not native.ready.wait(5):raise RuntimeError('入力監視の登録が完了しませんでした。')
            if not any(native.status[k] for k in ('raw','mouse_hook','keyboard_hook')):
                raise RuntimeError('入力監視を登録できません: '+'; '.join(native.status['errors']))
            with self.lock:
                self.arm_ns=time.perf_counter_ns()+delay*1_000_000_000
                self.phase='armed' if delay else 'recording'
            last_flush=time.monotonic()
            with (self.folder/'events.jsonl').open('x',encoding='utf-8') as stream:
                while True:
                    now=time.perf_counter_ns()
                    if now>=self.arm_ns:
                        with self.lock:
                            if self.phase=='armed':self.phase='recording'
                    timed_out=now>=self.arm_ns+duration*1_000_000_000
                    if self.stop_requested.is_set() or timed_out or not native.is_alive():
                        cutoff=min(self.stop_ns or now,self.arm_ns+duration*1_000_000_000)
                        native.stop_requested.set();native.join(timeout=3)
                        if native.is_alive():raise RuntimeError('入力監視の停止を確認できません。')
                        while not output.empty():self.append_event(output.get_nowait(),stream,cutoff)
                        break
                    try:
                        event=output.get(timeout=.02)
                        self.append_event(event,stream,min(self.stop_ns or self.arm_ns+duration*1_000_000_000,self.arm_ns+duration*1_000_000_000))
                    except queue.Empty:pass
                    if len(self.events)>=50000:
                        self.errors.append('50,000イベントに達したため記録を終了しました。');self.stop_requested.set()
                    if time.monotonic()-last_flush>.2:
                        stream.flush();last_flush=time.monotonic()
                stream.flush()
            if native.status['dropped']:self.errors.append(f"記録待ちキューで{native.status['dropped']}件の欠落がありました。")
            self.errors.extend(native.status['errors'])
        except Exception as exc:
            self.errors.append(str(exc))
        finally:
            native.stop_requested.set()
            if native.ident:native.join(timeout=3)
            with self.lock:
                self.phase='saving'
                self.end_ms=max(0,((self.stop_ns or time.perf_counter_ns())-self.arm_ns)/1e6) if self.arm_ns else 0
                self.end_ms=min(self.end_ms,duration*1000)
                self.metadata.update(duration_ms=self.end_ms,total=len(self.events),status='error' if self.errors else 'complete',
                                     ended_utc=datetime.now(timezone.utc).isoformat(),errors=list(self.errors),native=deepcopy(native.status))
            try:
                self.save()
            except Exception as exc:self.errors.append('ログ保存エラー: '+str(exc))
            with self.lock:self.phase='error' if self.errors else 'stopped'

    def append_event(self, event, stream, cutoff=None):
        stamp=event['t_ns']
        if stamp<self.arm_ns or cutoff is not None and stamp>cutoff or len(self.events)>=50000:return
        row={k:v for k,v in event.items() if k!='t_ns'}
        with self.lock:
            row.update(id=len(self.events)+1,t_ms=round(max((stamp-self.arm_ns)/1e6,self.events[-1]['t_ms'] if self.events else 0),6))
            self.events.append(row)
        stream.write(json.dumps(row,ensure_ascii=False)+'\n')

    def stop(self):
        with self.lock:
            if self.busy():
                self.stop_ns=time.perf_counter_ns();self.phase='stopping';self.stop_requested.set()
        return dict(stopping=self.busy())

    def save(self):
        data=self.snapshot()
        write_json(self.folder/'session.json',data)
        write_json(self.folder/'meta.json',data['metadata'])
        summary=analyze(data['events'],labels=data['labels']);summary.pop('details')
        write_json(self.folder/'summary.json',summary)

    def label(self, number, value):
        with self.lock:
            if type(number) is not int or not any(e['id']==number for e in self.events) or value not in ('intentional','suspected','unreviewed'):
                raise ValueError('分類対象が不正です。')
            self.labels[str(number)]=value
            if self.folder:write_json(self.folder/'annotations.json',self.labels)
        return dict(saved=True)

    def review(self, data, source='import', folder=None):
        validate_import(data)
        with self.lock:
            if self.busy():raise ValueError('記録中です。停止してから開いてください。')
            self.events=deepcopy(data['events']);self.labels=dict(data.get('labels',{}));self.metadata=deepcopy(data.get('metadata',{}))
            self.session_id=source+'-'+uuid.uuid4().hex[:8];self.native=None;self.errors=[];self.arm_ns=0
            self.end_ms=max(float(self.metadata.get('duration_ms',0)),self.events[-1]['t_ms'] if self.events else 0)
            if not math.isfinite(self.end_ms) or not 0<=self.end_ms<=86400000:raise ValueError('記録時間が不正です。')
            self.folder=folder;self.phase='demo' if source=='demo' else 'review'
            if source=='import':
                self.folder=self.sessions/(datetime.now().strftime('%Y%m%d-%H%M%S-')+uuid.uuid4().hex[:8])
                self.folder.mkdir()
                self.metadata['origin']='import'
                self.save()
        return dict(opened=True)

    def load(self, ident):
        if not isinstance(ident,str) or not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[a-f0-9]{8}',ident):raise ValueError('記録IDが不正です。')
        folder=(self.sessions/ident).resolve()
        if folder.parent!=self.sessions.resolve():raise ValueError('対象外のフォルダーです。')
        path=folder/'session.json'
        if path.exists():data=json.loads(path.read_text(encoding='utf-8'))
        else:
            meta=json.loads((folder/'meta.json').read_text(encoding='utf-8'));events=[]
            for line in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines():
                try:events.append(json.loads(line))
                except ValueError:break
            meta['note']='中断ログから復元。末尾の不完全な行は除外。 '+str(meta.get('note',''))
            data=dict(format='chatter-observer-v1',metadata=meta,events=events,labels={})
        if (folder/'annotations.json').exists():data['labels']=json.loads((folder/'annotations.json').read_text(encoding='utf-8'))
        return self.review(data,'saved',folder)

    def history(self):
        result=[]
        for folder in sorted(self.sessions.iterdir(),reverse=True):
            if not folder.is_dir():continue
            try:
                metadata=json.loads((folder/'meta.json').read_text(encoding='utf-8'))
                result.append(dict(id=folder.name,metadata=metadata))
            except (OSError,ValueError):continue
            if len(result)>=50:break
        return result

    def report(self, query):
        def val(name,default):return query.get(name,[default])[0]
        start=float(val('start','0'));end=float(val('end','inf'))
        if not math.isfinite(start) or start<0 or math.isnan(end) or end<start:raise ValueError('時間範囲が不正です。')
        data=self.snapshot()
        return analyze(data['events'],float(val('threshold','20')),val('stream','windows'),val('device','all'),
                       val('control','all'),val('injected','0')=='1',data['labels'],start,end)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,status,body,mime='application/json',filename=None):
        if not isinstance(body,bytes):body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode('utf-8')
        self.send_response(status);self.send_header('Content-Type',mime+'; charset=utf-8');self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers()
        try:self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError):pass
    def allowed(self,api=False,post=False):
        origin=self.headers.get('Origin');expected='http://'+self.server.address
        return self.headers.get('Host')==self.server.address and (not origin or origin==expected) and (not post or origin==expected) and (not api or secrets.compare_digest(self.headers.get('X-Chatter-Token',''),self.server.token))
    def do_GET(self):
        url=urlsplit(self.path);path=url.path;query=parse_qs(url.query)
        if not self.allowed(path.startswith('/api/')):return self.send(403,dict(error='起動URLからアクセスしてください。'))
        app=self.server.app
        try:
            if path=='/api/health':return self.send(200,dict(app='chatter-observer',closing=app.closing))
            if path=='/api/state':return self.send(200,app.state(int(query.get('since',['0'])[0]),query.get('session',[None])[0]))
            if path=='/api/history':return self.send(200,app.history())
            if path=='/api/analysis':
                report=app.report(query);details=report.pop('details')
                report['candidates']=[e for e in details if e['candidate']][-200:]
                report['recent']=details[-80:]
                return self.send(200,report)
            if path=='/api/export':
                kind=query.get('format',['session'])[0]
                if kind=='session':return self.send(200,app.snapshot(),filename='session.json')
                report=app.report(query)
                if kind=='csv':
                    stream=io.StringIO();columns=['id','t_ms','stream','device','control','action','injected','dd_ms','gap_ms','hold_ms','reason','classification']
                    writer=csv.DictWriter(stream,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(report['details'])
                    return self.send(200,('\ufeff'+stream.getvalue()).encode('utf-8'),'text/csv','intervals.csv')
                if kind=='report':
                    report.pop('details');report.update(format='chatter-guard-study-v1',metadata=app.snapshot()['metadata'],
                        ahk_notes=['downはキーリピートを除いた押下数。','Up→Downは解放後の再押下まで、Down→Downは押下間隔。',
                                   'WindowsとRaw Inputの件数を足さない。','検出しきい値は仮説であり、AHKの推奨抑止時間ではない。',
                                   '長押し・ドラッグ・意図した二度押しとキー解放の整合性を別途検証する。'])
                    return self.send(200,report,filename='ahk-chatter-study.json')
                raise ValueError('対象外の保存形式です。')
            assets={'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),'/style.css':('style.css','text/css'),'/icon.svg':('icon.svg','image/svg+xml')}
            if path in assets:
                file,mime=assets[path];return self.send(200,(ROOT/'web'/file).read_bytes(),mime)
            return self.send(404,dict(error='見つかりません。'))
        except (OSError,ValueError,TypeError,KeyError,OverflowError) as exc:return self.send(400,dict(error=str(exc)))
    def do_POST(self):
        if not self.allowed(True,True):return self.send(403,dict(error='起動画面から操作してください。'))
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=32*1024*1024 or self.headers.get_content_type()!='application/json':raise ValueError('リクエスト形式が不正です。')
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict):raise ValueError('JSONオブジェクトが必要です。')
            app=self.server.app;path=urlsplit(self.path).path
            with app.lock:
                if app.closing:raise ValueError('アプリは終了中です。')
                if path=='/api/start':result=app.start(data)
                elif path=='/api/stop':result=app.stop()
                elif path=='/api/demo':result=app.review(demo_session(),'demo')
                elif path=='/api/import':result=app.review(data)
                elif path=='/api/load':result=app.load(data.get('id'))
                elif path=='/api/label':result=app.label(data.get('id'),data.get('value'))
                elif path=='/api/shutdown':
                    if app.busy():raise ValueError('記録を停止してから終了してください。')
                    app.closing=True;result=dict(stopped=True)
                    threading.Thread(target=self.server.shutdown,daemon=True).start()
                else:raise ValueError('対象外の操作です。')
            return self.send(200,result)
        except (OSError,ValueError,TypeError,KeyError,OverflowError) as exc:return self.send(400,dict(error=str(exc)))


def make_server(app,port=0):
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.app=app;server.address=f'127.0.0.1:{server.server_port}';server.token=secrets.token_urlsafe(32)
    return server


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--no-browser',action='store_true');parser.add_argument('--port',type=int,default=0)
    args=parser.parse_args();runtime=ROOT/'browser-session.json'
    try:
        info=json.loads(runtime.read_text(encoding='utf-8'));u=urlsplit(info['url'])
        if u.scheme=='http' and u.hostname=='127.0.0.1':
            with urlopen(Request(info['url'].split('#')[0]+'api/health',headers={'X-Chatter-Token':u.fragment}),timeout=2) as response:health=json.load(response)
            if health.get('app')=='chatter-observer' and not health.get('closing'):
                if not args.no_browser:webbrowser.open(info['url'])
                return
    except (OSError,ValueError,KeyError):pass
    import msvcrt,os
    lock=(ROOT/'browser-session.lock').open('a+b')
    if lock.tell()==0:lock.write(b'0');lock.flush()
    lock.seek(0)
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        lock.close();raise RuntimeError('Chatter Scopeは既に起動しています。')
    app=Application();server=make_server(app,args.port);url='http://'+server.address+'/#'+server.token
    write_json(runtime,dict(url=url,pid=os.getpid()))
    if not args.no_browser:webbrowser.open(url)
    try:server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:pass
    finally:
        app.stop()
        if app.worker:app.worker.join(timeout=10)
        server.server_close()
        if runtime.exists() and json.loads(runtime.read_text(encoding='utf-8')).get('pid')==os.getpid():runtime.unlink()
        lock.close()


if __name__=='__main__':main()
