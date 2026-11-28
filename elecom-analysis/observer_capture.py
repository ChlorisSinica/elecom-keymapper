"""Dedicated Raw Input worker. GUI commands are queued, never device commands."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
from pathlib import Path
import queue
import threading
import time
import uuid

import dpi_probe as win
from observer_data import SessionLog, classify_source, decode_payload
from observer_distance import DISTANCE_GUIDE, DISTANCE_MM

GUIDE = (
    ('prepare', 5, 'マウスを机に置き、操作を止めてください。'),
    ('baseline', 5, '静止中の信号を観測しています。何も押さずに待ってください。'),
    ('control', 10, 'このEX-Gを少し動かし、ホイールを回してください。比較用の入力を確認します。'),
    ('settle', 5, 'マウスを止めてください。次にDPIボタンを操作します。'),
    ('dpi', 20, 'DPIスイッチ⑩を長押しし、LEDが点滅したら離してください。少し待って、もう1回長押しして離します。計2回切り替われば元に戻ります。マウスは動かさないでください。'),
    ('after', 5, 'ボタンを離し、そのまま静止してください。まもなく保存します。'),
)


class Observer(threading.Thread):
    def __init__(self, messages, base, guided=False, duration=300, distance_test=False, usb_capture=False):
        super().__init__(name='ElecomRawInputObserver', daemon=False)
        self.messages = messages
        self.base = base
        self.guided = guided
        self.guide = DISTANCE_GUIDE if distance_test else (GUIDE if guided else None)
        self.test_mode = 'distance' if distance_test else ('dpi_signal' if guided else 'free')
        self.duration = duration
        self.commands = queue.Queue()
        self.stop_requested = threading.Event()
        self.gui_omitted = 0
        self.folder = None
        self.usb_requested = usb_capture
        self.usb = None

    def post(self, message, important=False):
        try:
            self.messages.put_nowait(message)
        except queue.Full:
            self.gui_omitted += 1
            if important:
                try:
                    self.messages.get_nowait()
                    self.messages.put_nowait(message)
                except queue.Empty:
                    pass

    def run(self):
        log = None
        reason = '停止'
        try:
            log = SessionLog(self.base, self.test_mode)
            self.folder = log.folder
            rows = win.enumerate_caps(include_virtual=True)
            if not any(classify_source(r['path']) == 'receiver' for r in rows):
                raise RuntimeError('対象の無線受信機 VID_056E / PID_013D が見つかりません。')
            rows = [r for r in rows if (r.get('caps', {}).get('page'), r.get('caps', {}).get('usage')) not in ((1, 6), (1, 7))]
            root = Path(__file__).resolve().parent
            evidence = {}
            for relative in ('observer_capture.py', 'observer_data.py', 'observer_distance.py', 'observer_usb.py', 'observer_usb_analysis.py', 'native/selected-functions.asm', 'native/selected-functions.meta.json'):
                file = root / relative
                if file.is_file():
                    evidence[relative] = hashlib.sha256(file.read_bytes()).hexdigest()
            metadata = dict(interfaces=rows, guide=self.guide,
                            backend='Windows Raw Input + USBPcap' if self.usb_requested else 'Windows Raw Input',
                            observer_version=4, test_mode=self.test_mode, usb_requested=self.usb_requested,
                            distance_analysis_revision=2,
                            dpi_operation='long_press_until_led_response_then_release',
                            manual_url='https://www.elecom.co.jp/support/manual_web/products/type_01/m-xgx50mbsk/',
                            comparison_distance_mm=DISTANCE_MM if self.test_mode == 'distance' else None,
                            device_writes=False,
                            keyboard_recording=False, instruction_trace=False,
                            pointer_bits=c.sizeof(c.c_void_p)*8, rawinput_header_bytes=c.sizeof(win.Header),
                            artifact_sha256=evidence)
            (log.folder / 'metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
            if self.usb_requested:
                from observer_usb import UsbCapture, discover_target
                if not c.windll.shell32.IsUserAnAdmin():
                    raise RuntimeError('USB記録は管理者権限が必要です。「USB用GUIを管理者で開く」から起動してください。')
                target = discover_target()
                self.usb = UsbCapture(log.folder, target, log.elapsed)
                self.usb.start()
                if not self.usb.ready.wait(10):
                    raise RuntimeError('USB記録の開始がタイムアウトしました。')
                if self.usb.error:
                    raise RuntimeError(self.usb.error)
                self.post(log.record(dict(kind='usb_ready', target=target,
                                           detail=f"USB記録開始: {target['capture_device']} / アドレス {target['address']}")), important=True)
            reason = self.monitor(rows, log)
        except Exception as exc:
            reason = f'エラー: {exc}'
            self.post(dict(kind='error', detail=reason), important=True)
        finally:
            if self.usb:
                self.usb.stop_requested.set()
                self.usb.join()
                if self.usb.error:
                    reason = f'エラー: USB記録: {self.usb.error}'
                    self.post(dict(kind='error', detail=reason), important=True)
            if log:
                try:
                    log.close(reason)
                    if self.usb:
                        from observer_usb_analysis import analyze_usb
                        analyze_usb(log.folder)
                except Exception as exc:
                    self.post(dict(kind='error', detail=f'ログ保存エラー: {exc}'), important=True)
            self.post(dict(kind='finished', folder=str(log.folder) if log else '', reason=reason), important=True)

    def monitor(self, rows, log):
        user, kernel, bind = win.user, win.kernel, win.bind
        bind(user, 'GetRawInputDeviceInfoW', w.UINT, w.HANDLE, w.UINT, win.PTR, c.POINTER(w.UINT))
        bind(user, 'GetRawInputData', w.UINT, w.HANDLE, w.UINT, win.PTR, c.POINTER(w.UINT), w.UINT)
        bind(user, 'DefWindowProcW', c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        bind(user, 'RegisterClassW', w.WORD, c.POINTER(win.WindowClass))
        bind(user, 'CreateWindowExW', w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, win.PTR)
        bind(user, 'RegisterRawInputDevices', w.BOOL, c.POINTER(win.RawDevice), w.UINT, w.UINT)
        bind(user, 'PeekMessageW', w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
        bind(user, 'DispatchMessageW', c.c_ssize_t, c.POINTER(w.MSG))
        bind(user, 'DestroyWindow', w.BOOL, w.HWND)
        bind(user, 'UnregisterClassW', w.BOOL, w.LPCWSTR, w.HINSTANCE)
        bind(kernel, 'GetModuleHandleW', w.HMODULE, w.LPCWSTR)
        names = {}
        callback_errors = []
        last_motion_display = 0.0

        def device_name(handle):
            if handle not in names:
                size = w.UINT()
                if user.GetRawInputDeviceInfoW(handle, 0x20000007, None, c.byref(size)) == 0xffffffff:
                    return ''
                buf = c.create_unicode_buffer(size.value + 1)
                if user.GetRawInputDeviceInfoW(handle, 0x20000007, buf, c.byref(size)) == 0xffffffff:
                    return ''
                names[handle] = buf.value
            return names[handle]

        @win.CALLBACK
        def proc(hwnd, msg, wp, lp):
            nonlocal last_motion_display
            if msg == 255:
                try:
                    size = w.UINT()
                    if user.GetRawInputData(lp, 0x10000003, None, c.byref(size), c.sizeof(win.Header)) == 0xffffffff:
                        raise c.WinError(c.get_last_error())
                    if size.value < c.sizeof(win.Header):
                        raise ValueError('RAWINPUTヘッダーが不正')
                    buf = c.create_string_buffer(size.value)
                    got = user.GetRawInputData(lp, 0x10000003, buf, c.byref(size), c.sizeof(win.Header))
                    if got == 0xffffffff:
                        raise c.WinError(c.get_last_error())
                    if not c.sizeof(win.Header) <= got <= len(buf):
                        raise ValueError('RAWINPUT取得サイズが不正')
                    header = win.Header.from_buffer_copy(buf)
                    if header.size != got:
                        raise ValueError('RAWINPUTヘッダーと取得サイズが不一致')
                    path = device_name(header.device)
                    source = classify_source(path, header.type)
                    if source:
                        payload = bytes(buf)[c.sizeof(win.Header):got]
                        for row in decode_payload(header.type, payload):
                            row['path'] = path
                            row['source'] = source
                            row['rawinput_hex'] = bytes(buf)[:got].hex()
                            row['rawinput_header_bytes'] = c.sizeof(win.Header)
                            row = log.record(row)
                            # Every event is saved; only movement display is throttled.
                            motion_only = row['kind'] == 'mouse' and not row['button_flags']
                            if not motion_only or row['seconds'] - last_motion_display > .15:
                                self.post(row)
                                if motion_only:
                                    last_motion_display = row['seconds']
                except Exception as exc:
                    callback_errors.append(str(exc))
                    self.stop_requested.set()
            return user.DefWindowProcW(hwnd, msg, wp, lp)

        instance = kernel.GetModuleHandleW(None)
        name = 'ElecomObserver_' + uuid.uuid4().hex
        wc = win.WindowClass()
        wc.proc, wc.instance, wc.name = proc, instance, name
        if not user.RegisterClassW(c.byref(wc)):
            raise c.WinError(c.get_last_error())
        hwnd = None
        registered = False
        pairs = sorted({(r['caps']['page'], r['caps']['usage']) for r in rows
                        if 'caps' in r and r['caps']['input_bytes']} - {(1, 6), (1, 7)})
        try:
            hwnd = user.CreateWindowExW(0, name, name, 0, 0, 0, 0, 0, w.HWND(-3), None, instance, None)
            if not hwnd:
                raise c.WinError(c.get_last_error())
            if not pairs:
                raise RuntimeError('対象機器に観測可能なInput Reportがありません。')
            registrations = (win.RawDevice * len(pairs))(*(win.RawDevice(p, u, 0x100, hwnd) for p, u in pairs))
            if not user.RegisterRawInputDevices(registrations, len(pairs), c.sizeof(win.RawDevice)):
                raise c.WinError(c.get_last_error())
            registered = True
            ready_at = log.elapsed()
            self.post(log.record(dict(kind='ready', folder=str(log.folder), interfaces=rows,
                                      registered_pairs=pairs)), important=True)
            previous_phase = None
            last_stats = -1
            msg = w.MSG()
            while not self.stop_requested.is_set():
                if self.usb and (self.usb.error or not self.usb.is_alive()):
                    raise RuntimeError('USB記録が停止しました: ' + (self.usb.error or '予期しない終了'))
                elapsed = log.elapsed() - ready_at
                if self.guide:
                    end = 0
                    phase = None
                    for key, length, instruction in self.guide:
                        end += length
                        if elapsed < end:
                            phase = key
                            remaining = end - elapsed
                            break
                    if phase is None:
                        return '案内付きテスト完了'
                else:
                    if elapsed >= self.duration:
                        return '記録時間の上限に到達'
                    phase, instruction, remaining = 'manual', '通常操作・DPI操作を記録できます。目印を付けて比較してください。', self.duration - elapsed
                if phase != previous_phase:
                    previous_phase = log.phase = phase
                    self.post(log.record(dict(kind='phase', detail=instruction, duration_remaining=remaining)), important=True)
                while True:
                    try:
                        command = self.commands.get_nowait()
                    except queue.Empty:
                        break
                    self.post(log.record(dict(kind='marker', detail=command)), important=True)
                # Return regularly to stop/phase handling even under sustained input.
                pump_until = time.perf_counter() + .025
                while user.PeekMessageW(c.byref(msg), None, 0, 0, 1):
                    user.DispatchMessageW(c.byref(msg))
                    if time.perf_counter() >= pump_until:
                        break
                if elapsed - last_stats >= .5:
                    last_stats = elapsed
                    self.post(dict(kind='stats', seconds=elapsed, remaining=remaining,
                                   phase=phase, counts=dict(log.counts), gui_omitted=self.gui_omitted,
                                   usb_bytes=self.usb.bytes_written if self.usb else None), important=True)
                    log.file.flush()
                if log.bytes_written > 256 * 1024 * 1024:
                    return 'ログが256MBに達したため停止'
                time.sleep(.003)
            if callback_errors:
                raise RuntimeError(callback_errors[0])
            return 'ユーザーが停止'
        finally:
            if registered:
                remove = (win.RawDevice * len(pairs))(*(win.RawDevice(p, u, 1, None) for p, u in pairs))
                user.RegisterRawInputDevices(remove, len(pairs), c.sizeof(win.RawDevice))
            if hwnd:
                user.DestroyWindow(hwnd)
            user.UnregisterClassW(name, instance)
