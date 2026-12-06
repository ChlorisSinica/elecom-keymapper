"""Loopback-only browser UI for the ELECOM profile editor. No input injection."""
import argparse
from copy import deepcopy
from collections import deque
import ctypes
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import uuid
import webbrowser

from mapper_model import (ROOT, SETTINGS, SHORTCUT, WIRELESS, BLUETOOTH, BUTTONS,
    KEYS, KEEP, profile_doc, read_json, json_bytes, sha, get_profile, button_rows, settings_version,
    supported_versions, uses_extended_keys, describe_function, assignment_catalog, support_enabled,
    verify_compatibility, prepare, restoration, atomic_write)

LABELS = dict(BUTTONS, Button1='左クリック', Button2='右クリック',
              WheelUp='ホイール上', WheelDown='ホイール下', TiltLeft='チルト左', TiltRight='チルト右')


def build_id(root=ROOT):
    """Identifies the code loaded into this long-running process. Web files,
    compatibility.json and helper scripts are read on use and need no restart."""
    digest = hashlib.sha256()
    for name in ('mapper_web.py', 'mapper_model.py', 'mapper_runtime.py', 'key_observer.py'):
        digest.update(name.encode()+b'\0'+(Path(root)/name).read_bytes())
    return digest.hexdigest()[:16]


BUILD = build_id()


def elevated_support(action, settings=SETTINGS):
    verify_compatibility()
    folder = ROOT/'jobs'
    folder.mkdir(exist_ok=True)
    job = folder/(uuid.uuid4().hex+'.json')
    # The elevated helper may run as a different administrator account whose
    # LOCALAPPDATA is not this user's; pass the profile folder explicitly.
    job.write_bytes(json_bytes(dict(action=action, status='pending', settings=str(Path(settings).resolve()))))
    executable = Path(sys.executable).with_name('pythonw.exe')
    parameters = subprocess.list2cmdline([str(ROOT/'support_helper.py'), '--job', str(job)])
    shell = ctypes.windll.shell32.ShellExecuteW
    shell.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                      ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    shell.restype = ctypes.c_void_p
    result = shell(None, 'runas', str(executable), parameters, str(ROOT), 0)
    if not result or result <= 32:
        raise RuntimeError('Windowsの管理者確認が完了しませんでした。キー定義は変更していません。')
    deadline = time.monotonic()+300
    while time.monotonic() < deadline:
        try:
            data = read_json(job)
        except (OSError, ValueError):  # The helper may be replacing the file right now.
            time.sleep(.2)
            continue
        if data['status'] == 'error':
            raise RuntimeError(data['message'])
        if data['status'] == 'complete':
            return data
        time.sleep(.2)
    raise TimeoutError('管理者処理の結果が届きません。jobsフォルダーを確認してください。')


class Application:
    def __init__(self, settings=SETTINGS, shortcut=SHORTCUT, data_root=ROOT, read_only=False, verify=None,
                 manufacturer=None):
        self.settings, self.shortcut, self.data_root = Path(settings), Path(shortcut), Path(data_root)
        self.read_only = read_only
        # Resolved at construction so tests can substitute the installation check.
        self.verify = verify or verify_compatibility
        # Provides manufacturer_running() and start_manufacturer(); tests substitute a fake.
        if manufacturer is None:
            import mapper_runtime as manufacturer
        self.manufacturer = manufacturer
        self.lock = threading.RLock()
        self.plans = {}
        self.operation = None
        self.worker = None
        self.observer = None
        self.messages = queue.Queue(maxsize=2000)
        self.events = deque(maxlen=500)
        self.event_id = 0
        self.last_test = None
        self.test_summary = None
        self.held = []
        self.closing = False
        self.check_compatibility()

    def check_compatibility(self):
        """Re-checked on every poll so a Mouse Assistant update while running is noticed.
        Digests are cached by file size and time, so this is a few stat calls."""
        try:
            self.ma_version, self.compatibility_error = self.verify(), None
        except Exception as exc:
            self.ma_version, self.compatibility_error = None, str(exc)
        return self.ma_version, self.compatibility_error

    def drain(self):
        for _ in range(2000):
            try:
                row = self.messages.get_nowait()
            except queue.Empty:
                break
            if row['kind'] == 'key_test_event':
                self.event_id += 1
                self.events.append(dict(row['event'], id=self.event_id))
                self.held = row['event']['held']
            elif row['kind'] == 'key_test_ready':
                self.last_test = Path(row['folder'])
            elif row['kind'] == 'key_test_finished':
                self.last_test = Path(row['folder'])
                self.test_summary = row['summary']
                self.held = []

    def busy(self):
        return bool(self.operation and self.operation['status'] == 'running')

    def testing(self):
        return bool(self.observer and self.observer.is_alive())

    def manufacturer_running(self):
        """True or False; None when Windows does not allow the process check."""
        try:
            return bool(self.manufacturer.manufacturer_running())
        except OSError:
            return None

    def start_manufacturer(self):
        """The start button, and every launch of EX-G Launcher. Starts Mouse Assistant only
        when it is not running, and never during an apply, which restarts it itself."""
        with self.lock:
            if self.read_only:
                raise ValueError('検証モードではMouse Assistantを起動しません。')
            if self.manufacturer_running():
                return dict(started=False, running=True)
            # No version check: starting Mouse Assistant is what the version notice asks for.
            return self.start_operation('start', self.manufacturer.start_manufacturer, needs_compatibility=False)

    def state(self):
        with self.lock:
            self.drain()
            installed, error = self.check_compatibility()
            # Show the saved assignments even when the version is not verified;
            # editing stays blocked through "compatible".
            doc = profile_doc(self.settings/WIRELESS, check_version=False)
            saved_version = settings_version(doc)
            if not error and saved_version != installed:
                error = (f'設定ファイルのMouse Assistantバージョン（{saved_version}）が、インストール済みの{installed}と一致しません。'
                         'Mouse Assistantを一度起動して設定が更新されたことを確認してください。')
            shortcuts = read_json(self.shortcut)
            try:
                ready = support_enabled(shortcuts)
            except ValueError as exc:
                ready, error = False, str(exc)
            profiles = []
            for profile in doc['profile']['item']:
                layers = {}
                mode_buttons={r['name'] for r in button_rows(profile,'main') if r['function']['number']==516}
                for layer in ('main', 'sub'):
                    layers[layer] = [dict(name=r['name'], button_label=LABELS.get(r['name'], r['name']),
                        editable=r['name'] in BUTTONS and not (layer=='sub' and r['name'] in mode_buttons),
                        locked_reason='モード切替ボタンです。通常機能（Layer 0）で設定・解除できます。' if layer=='sub' and r['name'] in mode_buttons else '',
                        **describe_function(r['function'], profile, shortcuts))
                        for r in button_rows(profile, layer)]
                profiles.append(dict(id=profile['id'], name=profile['name'], layers=layers))
            history = []
            for path in sorted((self.data_root/'backups').glob('*/manifest.json'), reverse=True)[:30]:
                try:
                    manifest = read_json(path)
                    history.append(dict(id=path.parent.name, status=manifest['status'],
                                        changes=manifest['changes']))
                except (OSError, ValueError, KeyError):
                    continue
            peer = (self.settings/BLUETOOTH).read_bytes() if (self.settings/BLUETOOTH).exists() else b''
            revision = sha(json_bytes([doc, shortcuts])+peer)
            return dict(revision=revision, profiles=profiles, selected_profile=doc['profile']['select_id'],
                sync=doc['mouse'].get('sync', False), enabled=doc['mouse'].get('ma_enable', False),
                support_ready=ready, compatible=not error, compatibility_error=error,
                ma_version=installed, settings_version=saved_version, supported_versions=supported_versions(),
                # e.g. a Mouse Assistant update restored the original shortcut.json.
                extended_missing=not ready and uses_extended_keys(doc),
                driver_based=True, onboard=False, read_only=self.read_only, keys=KEYS,
                catalog=[] if error else assignment_catalog(shortcuts),closing=self.closing,
                manufacturer=dict(running=self.manufacturer_running()),
                operation=deepcopy(self.operation), history=history,
                test=dict(running=self.testing(), folder=str(self.last_test) if self.last_test else None,
                          events=list(self.events), held=self.held, summary=self.test_summary))

    def preview(self, data):
        with self.lock:
            if self.busy() or self.testing():
                raise ValueError('処理または入力確認の終了を待ってください。')
            if 'backup' in data:
                folder = (self.data_root/'backups'/data['backup']).resolve()
                if folder.parent != (self.data_root/'backups').resolve():
                    raise ValueError('対象外のバックアップです。')
                plan = restoration(folder, self.settings, self.shortcut)
            else:
                plan = prepare(self.settings, data['profile_id'], data['layer'], data['assignments'], self.shortcut)
            now = time.monotonic()
            self.plans = {k: v for k, v in self.plans.items() if now-v['created'] < 600}
            if len(self.plans) >= 32:
                self.plans.pop(next(iter(self.plans)))
            plan_id = secrets.token_urlsafe(24)
            self.plans[plan_id] = dict(plan=plan, created=now)
            return dict(id=plan_id, changes=plan['changes'], restoring=plan.get('restoring', False),
                        support_ready=plan.get('support_ready', True), expires_seconds=600)

    def start_operation(self, action, fn, needs_compatibility=True):
        if self.read_only:
            raise ValueError('検証モードでは実設定の変更を実行できません。')
        _, error = self.check_compatibility()
        if error and needs_compatibility:
            raise ValueError(error)
        if self.busy() or self.testing():
            raise ValueError('別の処理または入力確認が実行中です。')
        self.operation = dict(id=uuid.uuid4().hex, action=action, status='running')
        operation = self.operation
        def work():
            try:
                result = fn()
                with self.lock:
                    operation.update(status='complete', result=result)
            except Exception as exc:
                with self.lock:
                    operation.update(status='error', message=str(exc))
            finally:
                folder = self.data_root/'operations'
                folder.mkdir(exist_ok=True)
                (folder/(operation['id']+'.json')).write_bytes(json_bytes(operation))
        self.worker = threading.Thread(target=work, name='ElecomMappingOperation', daemon=False)
        self.worker.start()
        return dict(operation_id=operation['id'])

    def action(self, route, data):
        with self.lock:
            if self.closing:raise ValueError('アプリは終了処理中です。')
            if route == '/api/preview':
                return self.preview(data)
            if route == '/api/apply':
                pending = self.plans.get(data['plan_id'])
                if not pending or time.monotonic()-pending['created'] >= 600:
                    raise ValueError('変更内容の確認が期限切れです。もう一度確認してください。')
                from mapper_runtime import apply
                result = self.start_operation('apply', lambda: apply(pending['plan']))
                self.plans.pop(data['plan_id'], None)
                return result
            if route == '/api/support':
                action = data['action']
                if action not in ('install', 'remove'):
                    raise ValueError('対象外の操作です。')
                return self.start_operation(action, lambda: elevated_support(action, self.settings))
            if route == '/api/manufacturer/start':
                return self.start_manufacturer()
            if route == '/api/test/start':
                if self.busy() or self.testing():
                    raise ValueError('別の処理または入力確認が実行中です。')
                self.drain()
                self.events.clear()
                self.held, self.last_test, self.test_summary = [], None, None
                from key_observer import KeyObserver
                self.observer = KeyObserver(self.messages, self.data_root/'key-tests', duration=45)
                self.observer.start()
                return dict(started=True)
            if route == '/api/test/stop':
                if self.observer:
                    self.observer.stop_requested.set()
                return dict(stopping=True)
            raise ValueError('対象外の操作です。')


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)
    def log_message(self, *args):
        pass  # No request URLs or tokens in access logs.

    def respond(self, status, content, mime='application/json; charset=utf-8'):
        if not isinstance(content, bytes):
            content = json_bytes(content)
        self.send_response(status)
        for name, value in {
            'Content-Type': mime, 'Content-Length': str(len(content)), 'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
            'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def allowed(self, api=False, post=False):
        if self.headers.get('Host') != self.server.address:
            return False
        origin = self.headers.get('Origin')
        if origin and origin != 'http://'+self.server.address:
            return False
        if post and origin != 'http://'+self.server.address:
            return False
        return not api or secrets.compare_digest(self.headers.get('X-Mapper-Token', ''), self.server.token)

    def do_GET(self):
        route = urlsplit(self.path).path
        if not self.allowed(api=route.startswith('/api/')):
            return self.respond(403, dict(error='このPCの起動画面からアクセスしてください。'))
        try:
            if route == '/api/health':
                return self.respond(200, dict(app='elecom-keymapper', protocol=2, build=BUILD, closing=self.server.app.closing))
            if route == '/api/state':
                return self.respond(200, self.server.app.state())
            if route == '/api/log':
                name = parse_qs(urlsplit(self.path).query).get('file', ['summary'])[0]
                if name not in ('summary', 'events'):
                    raise ValueError('対象外のログです。')
                folder = self.server.app.last_test
                if not folder:
                    raise ValueError('入力確認のログはまだありません。')
                path = folder/('summary.json' if name == 'summary' else 'events.jsonl')
                return self.respond(200, path.read_bytes(), 'text/plain; charset=utf-8')
            assets = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'), '/icon.svg': ('icon.svg', 'image/svg+xml'),
                      '/assets/exg-setting.png':('assets/exg-setting.png','image/png'),'/assets/exg-home.png':('assets/exg-home.png','image/png'),
                      '/style.css': ('style.css', 'text/css'), '/README.md': ('../README.md', 'text/plain')}
            if route in assets:
                filename, mime = assets[route]
                return self.respond(200, (ROOT/'web'/filename).read_bytes(), mime+'; charset=utf-8')
            return self.respond(404, dict(error='見つかりません。'))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            self.respond(400, dict(error=str(exc)))

    def do_POST(self):
        if not self.allowed(api=True, post=True):
            return self.respond(403, dict(error='このPCの起動画面から操作してください。'))
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 32768 or self.headers.get_content_type() != 'application/json':
                raise ValueError('リクエスト形式が正しくありません。')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError('オブジェクトを指定してください。')
            route = urlsplit(self.path).path
            if route == '/api/shutdown':
                with self.server.app.lock:
                    if self.server.app.busy():
                        raise ValueError('設定処理が完了してから終了してください。')
                    self.server.app.closing=True
                    if self.server.app.observer:
                        self.server.app.observer.stop_requested.set()
                self.respond(200, dict(stopped=True))
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self.respond(200, self.server.app.action(route, data))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            self.respond(400, dict(error=str(exc)))


def make_server(app, port=0):
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.app, server.token = app, secrets.token_urlsafe(32)
    server.address = f'127.0.0.1:{server.server_port}'
    return server


def post_api(url, route):
    """POST to a running server the way its browser page does (token and same origin)."""
    from urllib.request import Request, urlopen
    parts = urlsplit(url)
    origin = 'http://'+parts.netloc
    request = Request(origin+route, data=b'{}', method='POST', headers={
        'X-Mapper-Token': parts.fragment, 'Origin': origin, 'Content-Type': 'application/json'})
    with urlopen(request, timeout=3) as response:
        return json.load(response)


def request_shutdown(url):
    """Ask a running server to exit. A busy one (apply in progress) refuses with HTTP 400."""
    try:
        return post_api(url, '/api/shutdown').get('stopped') is True
    except Exception:
        return False


def reuse_server(runtime, open_browser, build=None, start_manufacturer=False):
    """Open the running instance. An idle instance still running older code is
    stopped instead (returns False) so the launcher starts the updated files.
    With start_manufacturer, the instance also starts Mouse Assistant if it is not
    running; it refuses while busy, and an apply restarts Mouse Assistant anyway."""
    from urllib.request import Request, urlopen
    try:
        info = read_json(runtime)
        url = urlsplit(info['url'])
        if url.scheme != 'http' or url.hostname != '127.0.0.1' or url.path != '/':
            return False
        request = Request(info['url'].split('#')[0]+'api/health', headers={'X-Mapper-Token': url.fragment})
        with urlopen(request, timeout=2) as response:
            health = json.load(response)
            if health.get('app')!='elecom-keymapper' or health.get('closing'):
                return False
        if build and health.get('build') != build and request_shutdown(info['url']):
            return False
        if start_manufacturer:
            try:
                post_api(info['url'], '/api/manufacturer/start')
            except Exception:
                pass  # The page shows the stopped state and its start button.
        if open_browser:
            webbrowser.open(info['url'])
        return True
    except Exception:
        return False


def acquire_instance_lock(path):
    """The OS releases the byte lock even if the server crashes."""
    import msvcrt
    stream=Path(path).open('a+b')
    if stream.tell()==0:
        stream.write(b'0');stream.flush()
    stream.seek(0)
    try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        stream.close();return None
    return stream


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--read-only', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    if sys.version_info < (3, 12):
        raise RuntimeError(f'Python 3.12以降が必要です（現在 {sys.version.split()[0]}）。')
    runtime = ROOT/('validation/browser-session.json' if args.read_only else 'browser-session.json')
    runtime.parent.mkdir(exist_ok=True)
    deadline = time.monotonic()+10
    while True:
        if reuse_server(runtime, not args.no_browser, BUILD, start_manufacturer=not args.read_only):
            return
        instance_lock=acquire_instance_lock(runtime.with_suffix('.lock'))
        if instance_lock is not None:
            break
        # Another instance is starting, or an outdated one is still shutting down.
        # Never start a second writer just because a health request failed.
        if time.monotonic() > deadline:
            raise RuntimeError('EX-G Launcherは既に起動しています。既存のブラウザ画面を確認してください。')
        time.sleep(.2)
    app = Application(data_root=ROOT/'validation' if args.read_only else ROOT, read_only=args.read_only)
    server = make_server(app, args.port)
    if not args.read_only:
        # Mouse Assistant stays closed after, e.g., a cancelled Windows shutdown.
        try:
            app.start_manufacturer()  # Runs in the background; the page shows the result.
        except (OSError, ValueError):
            pass
    url = 'http://'+server.address+'/#'+server.token
    atomic_write(runtime,json_bytes(dict(url=url, pid=__import__('os').getpid(), read_only=args.read_only,
                                      started_utc=datetime.now(timezone.utc).isoformat())))
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        if app.observer:
            app.observer.stop_requested.set()
            app.observer.join(timeout=5)
        if app.worker:
            app.worker.join()
        server.server_close()
        try:
            if runtime.exists() and read_json(runtime).get('url') == url:
                runtime.unlink()
        finally:
            instance_lock.close()


def show_startup_error(exc):
    """Shortcut / pythonw launches have no console, so a failure would be silent."""
    if sys.stderr is None:
        ctypes.windll.user32.MessageBoxW(None, 'EX-G Launcherを起動できませんでした。\n\n'+str(exc), 'EX-G Launcher', 0x10)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        show_startup_error(exc)
        raise
