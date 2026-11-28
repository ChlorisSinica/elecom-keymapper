"""Windows observation only: Raw Input and pass-through low-level hooks."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import queue
import struct
import threading
import time
import uuid


def key_name(vk, scan=0, extended=False):
    if vk==0x10: vk=0xa1 if scan==0x36 else 0xa0
    elif vk==0x11: vk=0xa3 if extended else 0xa2
    elif vk==0x12: vk=0xa5 if extended else 0xa4
    if 0x70<=vk<=0x87: return f'F{vk-0x70+1}'
    if 0x30<=vk<=0x39 or 0x41<=vk<=0x5a: return chr(vk)
    return {8:'Backspace',9:'Tab',13:'Enter',27:'Escape',32:'Space',33:'PgUp',34:'PgDn',35:'End',36:'Home',37:'Left',38:'Up',39:'Right',40:'Down',45:'Insert',46:'Delete',0xa0:'LShift',0xa1:'RShift',0xa2:'LCtrl',0xa3:'RCtrl',0xa4:'LAlt',0xa5:'RAlt',0x5b:'LWin',0x5c:'RWin'}.get(vk,f'vk{vk:02X}')


class NativeCapture(threading.Thread):
    def __init__(self, output, keyboard='fkeys'):
        super().__init__(name='ChatterNativeCapture', daemon=False)
        self.output=output
        self.keyboard=keyboard
        self.stop_requested=threading.Event()
        self.ready=threading.Event()
        self.status=dict(raw=False, mouse_hook=False, keyboard_hook=False, dropped=0, errors=[])

    def accepts_key(self,vk):
        return self.keyboard=='all' and 1<=vk<255 or self.keyboard=='fkeys' and 0x7c<=vk<=0x87

    def emit(self, stamp, stream, device, label, kind, control, action, **extra):
        try:
            self.output.put_nowait(dict(t_ns=stamp,stream=stream,device=device,device_label=label,
                                        kind=kind,control=control,action=action,**extra))
        except queue.Full:
            self.status['dropped']+=1
            self.stop_requested.set()

    def run(self):
        try: self.observe()
        except Exception as exc:
            self.status['errors'].append(str(exc))
        finally: self.ready.set()

    def observe(self):
        user=c.WinDLL('user32',use_last_error=True)
        kernel=c.WinDLL('kernel32',use_last_error=True)
        def bind(lib,name,result,*args):
            fn=getattr(lib,name);fn.restype=result;fn.argtypes=list(args);return fn
        window_proc=c.WINFUNCTYPE(c.c_ssize_t,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
        hook_proc=c.WINFUNCTYPE(c.c_ssize_t,c.c_int,w.WPARAM,w.LPARAM)
        class WindowClass(c.Structure):
            _fields_=[('style',w.UINT),('proc',window_proc),('cls_extra',c.c_int),('wnd_extra',c.c_int),('instance',w.HINSTANCE),('icon',w.HICON),('cursor',w.HANDLE),('background',w.HBRUSH),('menu',w.LPCWSTR),('name',w.LPCWSTR)]
        class RawDevice(c.Structure):
            _fields_=[('page',w.USHORT),('usage',w.USHORT),('flags',w.DWORD),('window',w.HWND)]
        class Header(c.Structure):
            _fields_=[('type',w.DWORD),('size',w.DWORD),('device',w.HANDLE),('wparam',w.WPARAM)]
        class MouseHook(c.Structure):
            _fields_=[('point',w.POINT),('data',w.DWORD),('flags',w.DWORD),('time',w.DWORD),('extra',c.c_size_t)]
        class KeyboardHook(c.Structure):
            _fields_=[('vk',w.DWORD),('scan',w.DWORD),('flags',w.DWORD),('time',w.DWORD),('extra',c.c_size_t)]
        bind(kernel,'GetModuleHandleW',w.HMODULE,w.LPCWSTR)
        bind(user,'GetRawInputData',w.UINT,w.HANDLE,w.UINT,c.c_void_p,c.POINTER(w.UINT),w.UINT)
        bind(user,'GetRawInputDeviceInfoW',w.UINT,w.HANDLE,w.UINT,c.c_void_p,c.POINTER(w.UINT))
        bind(user,'DefWindowProcW',c.c_ssize_t,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
        bind(user,'RegisterClassW',w.WORD,c.POINTER(WindowClass))
        bind(user,'CreateWindowExW',w.HWND,w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,c.c_void_p)
        bind(user,'RegisterRawInputDevices',w.BOOL,c.POINTER(RawDevice),w.UINT,w.UINT)
        bind(user,'SetWindowsHookExW',w.HANDLE,c.c_int,hook_proc,w.HINSTANCE,w.DWORD)
        bind(user,'UnhookWindowsHookEx',w.BOOL,w.HANDLE)
        bind(user,'CallNextHookEx',c.c_ssize_t,w.HANDLE,c.c_int,w.WPARAM,w.LPARAM)
        bind(user,'PeekMessageW',w.BOOL,c.POINTER(w.MSG),w.HWND,w.UINT,w.UINT,w.UINT)
        bind(user,'DispatchMessageW',c.c_ssize_t,c.POINTER(w.MSG))
        bind(user,'DestroyWindow',w.BOOL,w.HWND)
        bind(user,'UnregisterClassW',w.BOOL,w.LPCWSTR,w.HINSTANCE)
        names={}
        def device_name(handle):
            if handle not in names:
                size=w.UINT()
                user.GetRawInputDeviceInfoW(handle,0x20000007,None,c.byref(size))
                path=''
                if 0<size.value<4096:
                    value=c.create_unicode_buffer(size.value+1)
                    if user.GetRawInputDeviceInfoW(handle,0x20000007,value,c.byref(size))!=0xffffffff:path=value.value
                ident=hashlib.sha256(path.encode()).hexdigest()[:10] if path else f'unknown-{handle}'
                label='ELECOM 仮想HID' if 'elcvirtualbus' in path.lower() else 'Raw Input'
                if 'vid_' in path.lower():
                    label=path.lower().split('vid_',1)[1].split('#',1)[0].upper()
                names[handle]=(ident,label+' · '+ident,path)
            return names[handle]
        def callback_error(exc):
            self.status['errors'].append(str(exc));self.stop_requested.set()
        @window_proc
        def proc(hwnd,msg,wp,lp):
            if msg==0xff:
                try:
                    stamp=time.perf_counter_ns()
                    size=w.UINT()
                    if user.GetRawInputData(lp,0x10000003,None,c.byref(size),c.sizeof(Header))==0xffffffff:raise c.WinError(c.get_last_error())
                    if not c.sizeof(Header)<=size.value<=65536:raise ValueError('Invalid Raw Input size')
                    buf=c.create_string_buffer(size.value)
                    got=user.GetRawInputData(lp,0x10000003,buf,c.byref(size),c.sizeof(Header))
                    if got==0xffffffff:raise c.WinError(c.get_last_error())
                    head=Header.from_buffer_copy(buf)
                    payload=buf.raw[c.sizeof(Header):got]
                    if head.type==0 and len(payload)>=24:
                        flags,data=struct.unpack_from('<HH',payload,4)
                        if flags:
                            ident,label,path=device_name(head.device)
                            for index,key in enumerate(('LButton','RButton','MButton','XButton1','XButton2')):
                                for bit,action in ((index*2,'down'),(index*2+1,'up')):
                                    if flags&(1<<bit):self.emit(stamp,'raw',ident,label,'button',key,action,path=path,injected=None)
                            for mask,key in ((0x400,'Wheel'),(0x800,'HWheel')):
                                if flags&mask:self.emit(stamp,'raw',ident,label,'wheel',key,'wheel',delta=c.c_short(data).value,path=path,injected=None)
                    elif head.type==1 and len(payload)>=16:
                        scan,flags,_,vk,_,_=struct.unpack_from('<HHHHII',payload)
                        if self.accepts_key(vk):
                            ident,label,path=device_name(head.device)
                            self.emit(stamp,'raw',ident,label,'key',key_name(vk,scan,bool(flags&2)),'up' if flags&1 else 'down',vk=vk,scan=scan,path=path,injected=None)
                except Exception as exc:callback_error(exc)
            return user.DefWindowProcW(hwnd,msg,wp,lp)
        @hook_proc
        def mouse(code,wp,lp):
            if code>=0 and wp!=0x200:
                try:
                    stamp=time.perf_counter_ns();data=MouseHook.from_address(lp)
                    keys={0x201:('LButton','down'),0x202:('LButton','up'),0x204:('RButton','down'),0x205:('RButton','up'),0x207:('MButton','down'),0x208:('MButton','up')}
                    if wp in (0x20b,0x20c):
                        keys[wp]=('XButton1' if data.data>>16==1 else 'XButton2','down' if wp==0x20b else 'up')
                    if wp in keys:
                        key,action=keys[wp]
                        self.emit(stamp,'windows','windows','Windows入力','button',key,action,injected=bool(data.flags&1),native_time_ms=data.time)
                    elif wp in (0x20a,0x20e):
                        self.emit(stamp,'windows','windows','Windows入力','wheel','Wheel' if wp==0x20a else 'HWheel','wheel',delta=c.c_short(data.data>>16).value,injected=bool(data.flags&1),native_time_ms=data.time)
                except Exception as exc:callback_error(exc)
            return user.CallNextHookEx(None,code,wp,lp)
        @hook_proc
        def keyboard(code,wp,lp):
            if code>=0 and wp in (0x100,0x101,0x104,0x105):
                try:
                    stamp=time.perf_counter_ns();data=KeyboardHook.from_address(lp)
                    if self.accepts_key(data.vk):
                        self.emit(stamp,'windows','windows','Windows入力','key',key_name(data.vk,data.scan,bool(data.flags&1)),'up' if wp in (0x101,0x105) else 'down',vk=data.vk,scan=data.scan,injected=bool(data.flags&0x10),native_time_ms=data.time)
                except Exception as exc:callback_error(exc)
            return user.CallNextHookEx(None,code,wp,lp)
        instance=kernel.GetModuleHandleW(None);name='ChatterObserver_'+uuid.uuid4().hex
        wc=WindowClass();wc.proc=proc;wc.instance=instance;wc.name=name
        atom=hwnd=None;hooks=[];registered=False
        usages=[2]+([6] if self.keyboard!='none' else [])
        try:
            atom=user.RegisterClassW(c.byref(wc))
            if not atom:raise c.WinError(c.get_last_error())
            hwnd=user.CreateWindowExW(0,name,name,0,0,0,0,0,w.HWND(-3),None,instance,None)
            if not hwnd:raise c.WinError(c.get_last_error())
            registrations=(RawDevice*len(usages))(*(RawDevice(1,usage,0x100,hwnd) for usage in usages))
            registered=bool(user.RegisterRawInputDevices(registrations,len(usages),c.sizeof(RawDevice)))
            self.status['raw']=registered
            if not registered:self.status['errors'].append('Raw Input: '+str(c.WinError(c.get_last_error())))
            for kind,callback,label in [(14,mouse,'mouse_hook')]+([(13,keyboard,'keyboard_hook')] if self.keyboard!='none' else []):
                handle=user.SetWindowsHookExW(kind,callback,instance,0)
                self.status[label]=bool(handle)
                if handle:hooks.append(handle)
                else:self.status['errors'].append(label+': '+str(c.WinError(c.get_last_error())))
            self.ready.set()
            message=w.MSG()
            while not self.stop_requested.is_set():
                deadline=time.perf_counter()+.02
                while user.PeekMessageW(c.byref(message),None,0,0,1):
                    user.DispatchMessageW(c.byref(message))
                    if time.perf_counter()>deadline:break
                self.stop_requested.wait(.001)
        finally:
            for handle in hooks:user.UnhookWindowsHookEx(handle)
            if registered:
                removal=(RawDevice*len(usages))(*(RawDevice(1,usage,1,None) for usage in usages))
                user.RegisterRawInputDevices(removal,len(usages),c.sizeof(RawDevice))
            if hwnd:user.DestroyWindow(hwnd)
            if atom:user.UnregisterClassW(name,instance)
