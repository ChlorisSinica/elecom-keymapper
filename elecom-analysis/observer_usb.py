"""Receiver-only USBPcap acquisition. No USB/HID commands or firmware writes.

USBPcap 1.5.4.0 USBPcap.h/thread.c and Microsoft's usbioctl.h define the
IOCTLs and packed layouts used here. The write-access handle configures the
capture driver only. Hub queries read Windows' enumeration information.
"""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import threading
import time

USBPCAP = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'USBPcap/USBPcapCMD.exe'
TARGET = (0x056E, 0x013D)
INVALID = c.c_void_p(-1).value
SET_BUFFER, START, STOP, HUB_LINK, SET_SNAPLEN = (0x226000, 0x22e004, 0x22e008, 0x22200c, 0x226010)
NODE_INFO, CONNECTION_INFO, CONNECTION_NAME = 0x220408, 0x220448, 0x220414


class Overlapped(c.Structure):
    _fields_ = [('internal', c.c_size_t), ('internal_high', c.c_size_t),
                ('offset', w.DWORD), ('offset_high', w.DWORD), ('event', w.HANDLE)]


def api():
    k = c.WinDLL('kernel32', use_last_error=True)
    signatures = {
        'CreateFileW': (w.HANDLE, [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]),
        'CloseHandle': (w.BOOL, [w.HANDLE]),
        'CreateEventW': (w.HANDLE, [c.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]),
        'ResetEvent': (w.BOOL, [w.HANDLE]),
        'WaitForSingleObject': (w.DWORD, [w.HANDLE, w.DWORD]),
        'DeviceIoControl': (w.BOOL, [w.HANDLE, w.DWORD, c.c_void_p, w.DWORD, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.POINTER(Overlapped)]),
        'ReadFile': (w.BOOL, [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.POINTER(Overlapped)]),
        'GetOverlappedResult': (w.BOOL, [w.HANDLE, c.POINTER(Overlapped), c.POINTER(w.DWORD), w.BOOL]),
        'CancelIoEx': (w.BOOL, [w.HANDLE, c.POINTER(Overlapped)]),
    }
    for name, (result, args) in signatures.items():
        fn = getattr(k, name)
        fn.restype, fn.argtypes = result, args
    return k


@contextmanager
def handle(k, path, access=0, share=3, flags=0):
    h = k.CreateFileW(path, access, share, None, 3, flags, None)
    if h == INVALID:
        raise c.WinError(c.get_last_error())
    try:
        yield h
    finally:
        k.CloseHandle(h)


def ioctl(k, h, code, data=b'', size=0, asynchronous=False):
    incoming = c.create_string_buffer(data) if data else None
    outgoing = c.create_string_buffer(size) if size else None
    count = w.DWORD()
    ov = Overlapped()
    if asynchronous:
        ov.event = k.CreateEventW(None, True, False, None)
        if not ov.event:
            raise c.WinError(c.get_last_error())
    try:
        ok = k.DeviceIoControl(h, code, incoming, len(data), outgoing, size,
                               c.byref(count), c.byref(ov) if asynchronous else None)
        if not ok:
            error = c.get_last_error()
            if not asynchronous or error != 997:
                raise c.WinError(error)
            if k.WaitForSingleObject(ov.event, 5000) != 0:
                k.CancelIoEx(h, c.byref(ov))
                k.GetOverlappedResult(h, c.byref(ov), c.byref(count), True)
                raise TimeoutError('USBPcap IOCTL timeout')
            if not k.GetOverlappedResult(h, c.byref(ov), c.byref(count), False):
                raise c.WinError(c.get_last_error())
        return outgoing.raw[:count.value] if outgoing is not None else b''
    finally:
        if ov.event:
            k.CloseHandle(ov.event)


def win_path(path):
    return '\\\\?\\' + path[4:] if path.startswith('\\??\\') else path if path.startswith('\\\\') else '\\\\.\\' + path


def connection(k, hub, port):
    # usbioctl.h uses pack(1): DeviceAddress offset 25, ConnectionStatus 31.
    data = ioctl(k, hub, CONNECTION_INFO, struct.pack('<I', port) + bytes(4092), 4096)
    if len(data) < 35:
        raise ValueError('USB connection information is truncated')
    vid, pid = struct.unpack_from('<HH', data, 12)
    return dict(port=port, vid=vid, pid=pid, address=struct.unpack_from('<H', data, 25)[0],
                connected=struct.unpack_from('<I', data, 31)[0] == 1,
                is_hub=bool(data[24]), device_descriptor_hex=data[4:22].hex())


def discover_target():
    """Map each USBPcap root to cached VID/PID and USB address, not port number."""
    if not USBPCAP.is_file():
        raise RuntimeError('USBPcapCMD.exeが見つかりません。')
    result = subprocess.run([str(USBPCAP), '--extcap-interfaces'], capture_output=True,
                            timeout=10, creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    interfaces = re.findall(r'\{value=(\\\\\.\\USBPcap\d+)\}', result.stdout.decode('utf-8'))
    if not interfaces:
        raise RuntimeError('USBPcapの観測系統がありません。Prepare-UsbCapture.ps1で状態を確認してください。')
    k, matches, errors = api(), [], []

    def visit(path, capture, ports=(), depth=0):
        if depth > 8:
            raise RuntimeError('USB hub nesting exceeds limit')
        with handle(k, win_path(path), 0x40000000) as hub:
            info = ioctl(k, hub, NODE_INFO, bytes(76), 76)
            if len(info) < 7:
                raise ValueError('USB hub information is truncated')
            for port in range(1, info[6] + 1):
                row = connection(k, hub, port)
                if not row['connected']:
                    continue
                if (row['vid'], row['pid']) == TARGET:
                    matches.append(dict(row, capture_device=capture, hub_path=win_path(path),
                                        port_chain=[*ports, port], bus=int(capture.split('USBPcap')[-1])))
                if row['is_hub']:
                    name = ioctl(k, hub, CONNECTION_NAME, struct.pack('<I', port) + bytes(4092), 4096)
                    if len(name) < 10:
                        raise ValueError('USB child hub name is truncated')
                    visit(name[8:].decode('utf-16-le').rstrip('\0'), capture, (*ports, port), depth+1)

    for capture in interfaces:
        try:
            with handle(k, capture) as h:
                root = ioctl(k, h, HUB_LINK, size=65536).decode('utf-16-le').rstrip('\0')
            visit(root, capture)
        except OSError as exc:
            errors.append(f'{capture}: {exc}')
    if errors:
        raise RuntimeError('USB系統の照合に失敗: ' + '; '.join(errors))
    if len(matches) != 1:
        raise RuntimeError(f'VID 056E / PID 013Dの受信機を一意に特定できません（{len(matches)}台）。')
    if not 1 <= matches[0]['address'] <= 127:
        raise ValueError('Invalid USB address')
    return matches[0]


def address_filter(address):
    if not 1 <= address <= 127:
        raise ValueError('Only one already-connected USB address (1..127) is allowed')
    bits = [0, 0, 0, 0]
    bits[address // 32] = 1 << (address % 32)
    return struct.pack('<4IB', *bits, 0)  # address 0 and filterAll are always clear.


class UsbCapture(threading.Thread):
    def __init__(self, folder, target, session_clock):
        super().__init__(name='ElecomUSBPcap', daemon=False)
        self.folder, self.target, self.session_clock = Path(folder), target, session_clock
        self.stop_requested = threading.Event()
        self.ready = threading.Event()
        self.error = None
        self.bytes_written = 0
        self.status = dict(target=target, backend='USBPcap driver 1.5.x', device_writes=False,
                           descriptor_injection=False, capture_all=False, capture_new=False,
                           drop_count_available=False, snaplen=65535, buffer_bytes=4*1024*1024)

    def run(self):
        try:
            self.acquire()
        except Exception as exc:
            self.error = str(exc)
            self.status['error'] = self.error
        finally:
            self.status['bytes_written'] = self.bytes_written
            self.status['stopped_session_seconds'] = self.session_clock()
            (self.folder / 'usb-capture.json').write_text(json.dumps(self.status, ensure_ascii=False, indent=2), encoding='utf-8')
            self.ready.set()

    def acquire(self):
        k = api()
        # Opening with write access affects only the USBPcap collector; no
        # WriteFile, HID SetFeature or USB vendor request is issued.
        with handle(k, self.target['hub_path'], 0x40000000) as hub:
            def verify():
                row = connection(k, hub, self.target['port'])
                if not row['connected'] or any(row[key] != self.target[key] for key in ('vid', 'pid', 'address', 'device_descriptor_hex')):
                    raise RuntimeError('受信機の接続・USBアドレスが変わったため記録を停止しました。')
            verify()
            with handle(k, self.target['capture_device'], 0xc0000000, 0, 0x40000000) as h:
                ioctl(k, h, SET_SNAPLEN, struct.pack('<I', 65535), asynchronous=True)
                ioctl(k, h, SET_BUFFER, struct.pack('<I', self.status['buffer_bytes']), asynchronous=True)
                ov = Overlapped()
                ov.event = k.CreateEventW(None, True, False, None)
                if not ov.event:
                    raise c.WinError(c.get_last_error())
                filtering, pending = False, False
                buf, got = c.create_string_buffer(65536), w.DWORD()
                try:
                    with (self.folder / 'usb.pcap').open('xb') as output:
                        ioctl(k, h, START, address_filter(self.target['address']), asynchronous=True)
                        filtering = True
                        self.status['started_session_seconds'] = self.session_clock()
                        self.status['epoch_minus_session_seconds'] = time.time() - self.session_clock()
                        self.status['address_filter_hex'] = address_filter(self.target['address']).hex()
                        self.ready.set()
                        last_verify, draining_since = time.perf_counter(), None
                        while True:
                            if self.stop_requested.is_set() and filtering:
                                ioctl(k, h, STOP, asynchronous=True)
                                filtering = False
                                draining_since = time.perf_counter()
                            if not pending:
                                k.ResetEvent(ov.event)
                                ok = k.ReadFile(h, buf, len(buf), c.byref(got), c.byref(ov))
                                if not ok and c.get_last_error() != 997:
                                    raise c.WinError(c.get_last_error())
                                pending = True
                            wait = k.WaitForSingleObject(ov.event, 100)
                            if wait == 0:
                                if not k.GetOverlappedResult(h, c.byref(ov), c.byref(got), False):
                                    raise c.WinError(c.get_last_error())
                                pending = False
                                if got.value:
                                    output.write(buf.raw[:got.value])
                                    self.bytes_written += got.value
                                    output.flush()
                                elif not filtering:
                                    break
                            elif wait != 258:
                                raise c.WinError(c.get_last_error())
                            if self.bytes_written >= 256*1024*1024:
                                raise RuntimeError('USBログが256MBに達しました。')
                            if not filtering and (wait == 258 or time.perf_counter()-draining_since > 2):
                                break
                            if time.perf_counter() - last_verify > .5:
                                verify()
                                last_verify = time.perf_counter()
                        verify()
                        end_offset = time.time() - self.session_clock()
                        self.status['wall_clock_drift_seconds'] = end_offset - self.status['epoch_minus_session_seconds']
                finally:
                    try:
                        if filtering:
                            ioctl(k, h, STOP, asynchronous=True)
                    finally:
                        if pending:
                            k.CancelIoEx(h, c.byref(ov))
                            # Keep the buffer and OVERLAPPED alive until cancellation completes.
                            completed = k.GetOverlappedResult(h, c.byref(ov), c.byref(got), True)
                            # If completion won the cancellation race, preserve its bytes.
                            if completed and got.value:
                                with (self.folder / 'usb.pcap').open('ab') as output:
                                    output.write(buf.raw[:got.value])
                                self.bytes_written += got.value
                        k.CloseHandle(ov.event)


if __name__ == '__main__':
    print(json.dumps(discover_target(), ensure_ascii=False, indent=2))
