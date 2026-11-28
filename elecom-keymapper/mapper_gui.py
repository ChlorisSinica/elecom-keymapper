"""EX-G key assignment GUI. Standard-library Tk; manufacturer driver backend."""
import argparse
import json
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk

from mapper_model import (ROOT, SETTINGS, SHORTCUT, WIRELESS, KEYS, BUTTONS, KEEP,
    read_json, profile_doc, get_profile, button_rows, settings_version, supported_versions,
    support_enabled, verify_compatibility, prepare, restoration, describe_function)


class App:
    def __init__(self, root, settings=SETTINGS, shortcut=SHORTCUT, smoke=False):
        self.root, self.settings, self.shortcut, self.smoke = root, Path(settings), Path(shortcut), smoke
        self.messages = queue.Queue(maxsize=1000)
        self.busy = False
        self.worker = None
        self.test_worker = None
        self.plan = None
        self.last_backup = None
        self.last_test = None
        self.compatible = False
        self.closing = False
        self.drafts = {}
        self.view_key = None
        root.title('EX-G Key Mapper — F13〜F24の割り当て')
        root.geometry('1060x820')
        root.minsize(960, 740)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', font=('Yu Gothic UI', 10))
        style.configure('TFrame', background='#eef3f8')
        style.configure('TLabel', background='#eef3f8', foreground='#193247')
        style.configure('Title.TLabel', font=('Yu Gothic UI', 23, 'bold'))
        style.configure('Accent.TButton', font=('Yu Gothic UI', 11, 'bold'), padding=(14, 9))
        style.configure('TButton', padding=(10, 7))
        style.configure('Hint.TLabel', foreground='#536a7b')
        body = ttk.Frame(root, padding=20)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='EX-G Key Mapper', style='Title.TLabel').pack(anchor='w')
        ttk.Label(body, text='F13〜F24を、ホイールクリック・サイドボタン・追加ボタンへ割り当て', style='Hint.TLabel').pack(anchor='w', pady=(0,8))
        tk.Label(body, text='ELECOMのWindowsドライバーを使う方式です。マウス本体への保存には対応していません。',
                 bg='#dceaf8', fg='#183d61', font=('Yu Gothic UI',11), padx=12,pady=10,anchor='w').pack(fill='x')
        self.status = tk.StringVar(value='現在の設定を読み込んでいます…')
        self.support_status = tk.StringVar()
        self.profile_info = tk.StringVar()
        ttk.Label(body, textvariable=self.status, wraplength=1000).pack(anchor='w',pady=9)
        tabs = ttk.Notebook(body)
        tabs.pack(fill='both',expand=True)
        assign_outer=ttk.Frame(tabs,padding=0)
        assign_tab=self.scroll_panel(assign_outer)
        recognition_tab=ttk.Frame(tabs,padding=14)
        test_tab=ttk.Frame(tabs,padding=14)
        history_tab=ttk.Frame(tabs,padding=14)
        tabs.add(assign_outer,text='ボタンの割り当て')
        tabs.add(recognition_tab,text='現在の割り当てを認識')
        tabs.add(test_tab,text='入力確認')
        tabs.add(history_tab,text='バックアップと復元')
        support = ttk.Frame(assign_tab)
        support.pack(fill='x',pady=(0,10))
        self.support_button=ttk.Button(support,text='① F13〜F24の利用準備',command=lambda:self.prepare_support('install'))
        self.support_button.pack(side='left')
        ttk.Label(support,textvariable=self.support_status,wraplength=650).pack(side='left',padx=12)
        selectors=ttk.Frame(assign_tab)
        selectors.pack(fill='x',pady=(0,8))
        ttk.Label(selectors,text='プロファイル').pack(side='left')
        self.profile_var=tk.StringVar()
        self.profile_picker=ttk.Combobox(selectors,textvariable=self.profile_var,state='readonly',width=36)
        self.profile_picker.pack(side='left',padx=8)
        self.profile_picker.bind('<<ComboboxSelected>>',lambda _:self.render_assignments())
        self.layer_var=tk.StringVar(value='通常の機能')
        self.layer_picker=ttk.Combobox(selectors,textvariable=self.layer_var,values=('通常の機能','サブ機能'),state='readonly',width=14)
        self.layer_picker.pack(side='left')
        self.layer_picker.bind('<<ComboboxSelected>>',lambda _:self.render_assignments())
        self.reload_button=ttk.Button(selectors,text='再読込',command=self.reload)
        self.reload_button.pack(side='right')
        ttk.Label(assign_tab,textvariable=self.profile_info,style='Hint.TLabel',wraplength=950).pack(anchor='w',pady=(0,8))
        grid=ttk.Frame(assign_tab)
        grid.pack(fill='x')
        for column,text in enumerate(('ボタン','現在の割り当て','新しい割り当て')):
            ttk.Label(grid,text=text,font=('Yu Gothic UI',10,'bold')).grid(row=0,column=column,sticky='w',padx=10,pady=5)
        grid.columnconfigure(0,weight=2)
        grid.columnconfigure(1,weight=2)
        grid.columnconfigure(2,weight=1)
        self.current_labels,self.assignments,self.pickers={},{},[]
        for index,(button,label) in enumerate(BUTTONS.items(),1):
            ttk.Label(grid,text=f'{label}  ·  {button}').grid(row=index,column=0,sticky='w',padx=10,pady=5)
            current=tk.StringVar()
            self.current_labels[button]=current
            ttk.Label(grid,textvariable=current).grid(row=index,column=1,sticky='w',padx=10)
            variable=tk.StringVar(value=KEEP)
            self.assignments[button]=variable
            picker=ttk.Combobox(grid,textvariable=variable,values=(KEEP,*KEYS),state='readonly',width=17)
            picker.grid(row=index,column=2,sticky='ew',padx=10)
            picker.bind('<<ComboboxSelected>>',lambda _:self.invalidate())
            self.pickers.append(picker)
        ttk.Label(assign_tab,text='左・右クリックとスクロールは現在の設定を維持します。DPIボタンは対象外です。',style='Hint.TLabel').pack(anchor='w',pady=(10,8))
        actions=ttk.Frame(assign_tab)
        actions.pack(fill='x')
        self.preview_button=ttk.Button(actions,text='② 変更内容を確認',command=self.preview)
        self.preview_button.pack(side='left')
        self.apply_button=ttk.Button(actions,text='③ Mouse Assistantを再起動して適用',style='Accent.TButton',state='disabled',command=self.apply)
        self.apply_button.pack(side='left',padx=10)
        self.preview_text=self.text_panel(assign_tab,height=6)
        self.set_text(self.preview_text,'ボタンとFキーを選び、「変更内容を確認」を押してください。\n適用前に既存の設定をバックアップします。')
        ttk.Label(assign_tab,text='Mouse Assistantで編集中の設定は、適用前に保存してください。',style='Hint.TLabel').pack(anchor='w',pady=(6,0))
        self.build_recognition(recognition_tab)
        self.build_test(test_tab)
        self.build_history(history_tab)
        footer=ttk.Frame(body)
        footer.pack(fill='x',pady=(10,0))
        self.target_info=tk.StringVar(value='対象: EX-G PRO 056E:013D / 013E · Mouse Assistant '+' / '.join(supported_versions()))
        ttk.Label(footer,textvariable=self.target_info,style='Hint.TLabel').pack(side='left')
        ttk.Button(footer,text='使い方',command=lambda:os.startfile(str(ROOT/'README.md'))).pack(side='right')
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.after(80,self.poll)
        self.reload()
        self.root.after(2000,self.watch_settings)

    def scroll_panel(self,parent):
        canvas=tk.Canvas(parent,bg='#eef3f8',highlightthickness=0)
        scroll=ttk.Scrollbar(parent,orient='vertical',command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True)
        interior=ttk.Frame(canvas,padding=14)
        item=canvas.create_window(0,0,window=interior,anchor='nw')
        interior.bind('<Configure>',lambda _:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(item,width=e.width))
        def scroll_wheel(event):
            widget=self.root.winfo_containing(event.x_root,event.y_root)
            while widget is not None:
                if widget==interior:
                    if not isinstance(event.widget,ttk.Combobox):canvas.yview_scroll(-int(event.delta/120),'units')
                    break
                widget=getattr(widget,'master',None)
        self.root.bind_all('<MouseWheel>',scroll_wheel,add='+')
        return interior

    def build_recognition(self,parent):
        ttk.Label(parent,text='保存されている全ボタンの割り当て',font=('Yu Gothic UI',14,'bold')).pack(anchor='w')
        ttk.Label(parent,textvariable=self.profile_var).pack(anchor='w',pady=6)
        ttk.Label(parent,text='選択したプロファイルの通常機能とサブ機能を読み取ります。実際の出力は「入力確認」で確かめられます。',wraplength=940,style='Hint.TLabel').pack(anchor='w')
        frame=ttk.Frame(parent);frame.pack(fill='both',expand=True,pady=12)
        self.recognition=ttk.Treeview(frame,columns=('button','main','sub'),show='headings',height=13)
        for name,label,width in (('button','ボタン',190),('main','通常の割り当て',340),('sub','サブ機能の割り当て',340)):
            self.recognition.heading(name,text=label);self.recognition.column(name,width=width)
        scroll=ttk.Scrollbar(frame,orient='vertical',command=self.recognition.yview)
        self.recognition.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');self.recognition.pack(fill='both',expand=True)
        ttk.Label(parent,text='メーカーの保存設定を読み取った結果です。アプリ別の自動切り替えやボタンの現在の保持状態は「入力確認」と照合してください。',wraplength=940,style='Hint.TLabel').pack(anchor='w')

    def watch_settings(self):
        if not self.closing:
            try:
                stamp=((self.settings/WIRELESS).stat().st_mtime_ns,self.shortcut.stat().st_mtime_ns)
                if not self.busy and stamp!=getattr(self,'settings_stamp',None):self.reload()
            except OSError:pass
            self.root.after(2000,self.watch_settings)

    @staticmethod
    def text_panel(parent,height=12):
        frame=ttk.Frame(parent)
        frame.pack(fill='both',expand=True,pady=(8,0))
        text=tk.Text(frame,wrap='word',height=height,font=('Yu Gothic UI',10),bg='white',fg='#203a4e',relief='flat',padx=10,pady=8)
        scroll=ttk.Scrollbar(frame,orient='vertical',command=text.yview)
        text.configure(yscrollcommand=scroll.set,state='disabled')
        text.pack(side='left',fill='both',expand=True)
        scroll.pack(side='right',fill='y')
        return text

    @staticmethod
    def set_text(widget,value):
        widget.configure(state='normal');widget.delete('1.0','end');widget.insert('end',value);widget.configure(state='disabled')

    def build_test(self,parent):
        ttk.Label(parent,text='割り当てたボタンを長めに押し、押したままホイールを回してから離してください。',wraplength=940).pack(anchor='w')
        ttk.Label(parent,text='ELECOM仮想HIDから出るキーとホイールを記録します。コピーなどの現在の割り当ても確認できます。',style='Hint.TLabel').pack(anchor='w',pady=6)
        actions=ttk.Frame(parent);actions.pack(fill='x',pady=8)
        self.test_button=ttk.Button(actions,text='入力確認を開始（45秒）',command=self.start_test)
        self.test_button.pack(side='left')
        self.test_stop=ttk.Button(actions,text='停止',state='disabled',command=self.stop_test)
        self.test_stop.pack(side='left',padx=10)
        ttk.Button(actions,text='確認ログを開く',command=lambda:self.open_folder(self.last_test or ROOT/'key-tests')).pack(side='right')
        self.key_state=tk.StringVar(value='押されているキー: なし')
        ttk.Label(parent,textvariable=self.key_state,font=('Yu Gothic UI',16,'bold')).pack(anchor='w',pady=8)
        self.test_text=self.text_panel(parent)
        self.set_text(self.test_text,'ここでキー入力の発生と保持を確認できます。\n\n押下と解放が届くだけでなく、ボタンを押している間にFキーの状態が維持されるかを確認してください。\n\nこのアプリはキーを生成しません。入力の確認を停止した後も、割り当てはメーカーのドライバーが処理します。')

    def build_history(self,parent):
        ttk.Label(parent,text='適用前のプロファイルを保存します。復元するとMouse Assistantを再起動します。',wraplength=950).pack(anchor='w')
        ttk.Label(parent,text='適用後に別の編集があった場合は、上書きを避けるため自動復元を中止します。',style='Hint.TLabel').pack(anchor='w',pady=6)
        controls=ttk.Frame(parent);controls.pack(fill='x',pady=8)
        self.backup_var=tk.StringVar()
        self.backup_picker=ttk.Combobox(controls,textvariable=self.backup_var,state='readonly',width=44)
        self.backup_picker.pack(side='left')
        self.restore_button=ttk.Button(controls,text='この適用の前へ戻す',command=self.restore)
        self.restore_button.pack(side='left',padx=10)
        ttk.Button(controls,text='バックアップを開く',command=lambda:self.open_folder(ROOT/'backups')).pack(side='right')
        self.history_text=self.text_panel(parent)
        ttk.Button(parent,text='F13〜F24の追加定義を解除',command=lambda:self.prepare_support('remove')).pack(anchor='w',pady=(12,0))
        ttk.Label(parent,text='追加定義の解除は、F13〜F24を使う割り当てを戻してから実行できます。',style='Hint.TLabel').pack(anchor='w',pady=5)

    def reload(self):
        if self.busy:return
        try:
            self.doc=profile_doc(self.settings/WIRELESS)
            version=settings_version(self.doc) if self.smoke else verify_compatibility()
            if settings_version(self.doc)!=version:
                raise ValueError(f'設定ファイルのMouse Assistantバージョン（{settings_version(self.doc)}）が、インストール済みの{version}と一致しません。Mouse Assistantを一度起動してください。')
            self.target_info.set(f'対象: EX-G PRO 056E:013D / 013E · Mouse Assistant {version}')
            self.profiles={f"{p['name']}  ·  {p['id'][:8]}":p['id'] for p in self.doc['profile']['item']}
            if not self.profiles:raise ValueError('プロファイルがありません。')
            self.profile_picker.configure(values=list(self.profiles))
            if self.profile_var.get() not in self.profiles:
                selected=next((label for label,key in self.profiles.items() if key==self.doc['profile']['select_id']),next(iter(self.profiles)))
                self.profile_var.set(selected)
            self.shortcuts=read_json(self.shortcut)
            self.ready=support_enabled(self.shortcuts)
            self.settings_stamp=((self.settings/WIRELESS).stat().st_mtime_ns,self.shortcut.stat().st_mtime_ns)
            self.support_status.set('準備済み' if self.ready else '初回のみ必要です。Windowsの管理者確認が表示されます。')
            self.compatible=True
            self.status.set(f'Mouse Assistant {version} の設定を読み込みました。')
            self.render_assignments()
            self.refresh_history()
        except Exception as exc:
            self.compatible=False
            self.status.set('読み込みエラー: '+str(exc))
        self.update_buttons()

    def render_assignments(self):
        if self.view_key:
            self.drafts[self.view_key]={name:var.get() for name,var in self.assignments.items()}
        profile_id=self.profiles[self.profile_var.get()]
        layer='main' if self.layer_var.get()=='通常の機能' else 'sub'
        self.view_key=(profile_id,layer)
        profile=get_profile(self.doc,profile_id)
        existing={row['name']:row['function'] for row in button_rows(profile,layer)}
        for button in BUTTONS:
            self.current_labels[button].set(describe_function(existing[button],profile,self.shortcuts)['label'])
            self.assignments[button].set(self.drafts.get(self.view_key,{}).get(button,KEEP))
        sync='無線・Bluetoothの両方へ適用（既存の同期設定が有効）' if self.doc['mouse'].get('sync') else '無線受信機の設定へ適用'
        self.profile_info.set(sync+('' if self.doc['mouse']['ma_enable'] else ' / Mouse Assistantの割り当て機能が現在無効です。メーカー画面で有効にしてください。'))
        self.recognition.delete(*self.recognition.get_children())
        mains={r['name']:r['function'] for r in button_rows(profile,'main')}
        subs={r['name']:r['function'] for r in button_rows(profile,'sub')}
        labels=dict(BUTTONS,Button1='左クリック',Button2='右クリック',WheelUp='ホイール上',WheelDown='ホイール下',TiltLeft='チルト左',TiltRight='チルト右')
        for name in mains:
            values=(f"{labels.get(name,name)} · {name}",describe_function(mains[name],profile,self.shortcuts)['label'],
                    describe_function(subs[name],profile,self.shortcuts)['label'] if name in subs else '設定なし')
            self.recognition.insert('','end',values=values)
        self.invalidate()

    def invalidate(self):
        self.plan=None
        self.apply_button.configure(state='disabled')

    def preview(self):
        try:
            self.plan=prepare(self.settings,*self.view_key,{button:var.get() for button,var in self.assignments.items()},shortcut=self.shortcut)
            lines=[f"{self.profile_var.get()} / {self.layer_var.get()}"]
            for change in self.plan['changes']:
                lines.append(f"{change['connection']} · {change['button']}: {change['before']} → {change['after']}")
            if not self.plan['support_ready']:lines+=['','先に「F13〜F24の利用準備」を実行してください。']
            self.set_text(self.preview_text,'\n'.join(lines))
            self.status.set('変更内容を確認できます。適用するとメーカーアプリを再起動します。')
        except Exception as exc:
            self.plan=None;self.status.set(str(exc))
        self.update_buttons()

    def background(self,action,fn):
        if self.busy:return
        self.busy=True;self.update_buttons()
        def run():
            try:self.messages.put(dict(kind='operation_done',action=action,result=fn()))
            except Exception as exc:self.messages.put(dict(kind='operation_error',action=action,error=str(exc)))
        self.worker=threading.Thread(target=run,name='ElecomMapperOperation',daemon=False)
        self.worker.start()

    def prepare_support(self,action):
        if self.smoke:raise RuntimeError('System changes are disabled during GUI smoke tests')
        if self.busy or (self.test_worker and self.test_worker.is_alive()):return
        self.status.set('Windowsの管理者確認後にキー定義を更新します。')
        from mapper_web import elevated_support
        self.background('support',lambda:elevated_support(action,self.settings))

    def apply(self):
        if not self.plan or self.smoke or self.busy:return
        from mapper_runtime import apply
        plan=self.plan
        self.status.set('バックアップを作成し、Mouse Assistantへ適用しています…')
        self.background('apply',lambda:apply(plan))

    def restore(self):
        if not self.backup_var.get() or self.smoke or self.busy:return
        try:
            plan=restoration(ROOT/'backups'/self.backup_var.get(),self.settings,self.shortcut)
            from mapper_runtime import apply
            self.status.set('設定を復元し、Mouse Assistantを再起動しています…')
            self.background('restore',lambda:apply(plan))
        except Exception as exc:self.status.set(str(exc))

    def refresh_history(self):
        candidates=[]
        lines=[]
        for path in sorted((ROOT/'backups').glob('*/manifest.json'),reverse=True):
            try:
                data=read_json(path)
                if data['status']=='applied':candidates.append(path.parent.name)
                lines.append(path.parent.name+' / '+data['status'])
                lines.extend('  '+json.dumps(change,ensure_ascii=False) for change in data['changes'])
            except (OSError,ValueError,KeyError):continue
        self.backup_picker.configure(values=candidates)
        if candidates:self.backup_var.set(candidates[0])
        self.set_text(self.history_text,'\n'.join(lines) or 'まだ割り当てを適用していません。')

    def start_test(self,duration=45):
        if self.busy or (self.test_worker and self.test_worker.is_alive()):return
        from key_observer import KeyObserver
        self.test_worker=KeyObserver(self.messages,ROOT/('validation/key-tests' if self.smoke else 'key-tests'),duration)
        self.set_text(self.test_text,'入力の確認を開始しています…\n')
        self.test_worker.start()
        self.update_buttons()

    def stop_test(self):
        if self.test_worker:self.test_worker.stop_requested.set()

    def update_buttons(self):
        testing=bool(self.test_worker and self.test_worker.is_alive())
        available=self.compatible and not self.busy and not testing
        for widget in (self.support_button,self.preview_button,self.reload_button,self.restore_button):
            widget.configure(state='normal' if available else 'disabled')
        self.apply_button.configure(state='normal' if available and self.plan and self.plan['support_ready'] else 'disabled')
        for widget in (self.profile_picker,self.layer_picker,*self.pickers):widget.configure(state='readonly' if available else 'disabled')
        self.test_button.configure(state='normal' if not self.busy and not testing else 'disabled')
        self.test_stop.configure(state='normal' if testing else 'disabled')

    def poll(self):
        for _ in range(200):
            try:row=self.messages.get_nowait()
            except queue.Empty:break
            kind=row['kind']
            if kind.startswith('operation_'):
                self.busy=False
                if kind=='operation_done':
                    result=row['result']
                    if result.get('backup'):self.last_backup=Path(result['backup'])
                    if row['action'] in ('apply','restore'):
                        self.drafts.clear();self.view_key=None
                    self.reload();self.status.set(result['message'])
                else:
                    self.status.set(row['error']);self.refresh_history();self.update_buttons()
            elif kind=='key_test_ready':
                self.last_test=Path(row['folder'])
                self.status.set('入力確認中 — ボタンを押したままホイールを回し、最後にボタンを離してください。')
            elif kind=='key_test_event':
                event=row['event']
                self.key_state.set('押されているキー: '+(', '.join(event['held']) or 'なし'))
                if event['type'] in ('key','mouse_button'):
                    detail=f"{event['key']} {dict(down='押下',up='解放',repeat='リピート')[event['action']]}"
                else:detail=f"ホイール {event['delta']:+} / 保持: {', '.join(event['held']) or 'なし'} / Windows状態: {', '.join(event['os_held']) or 'なし'}"
                self.test_text.configure(state='normal')
                self.test_text.insert('end',f"{event['seconds']:7.3f}秒  {detail}\n")
                if int(self.test_text.index('end-1c').split('.')[0])>500:self.test_text.delete('1.0','2.0')
                self.test_text.see('end');self.test_text.configure(state='disabled')
            elif kind=='key_test_finished':
                summary=row['summary'];self.last_test=Path(row['folder'])
                self.status.set('入力確認終了: '+(summary['error'] or f"保持中のホイール {summary['wheel_while_held']}件 / ログ: {self.last_test.name}"))
                self.test_text.configure(state='normal')
                self.test_text.insert('end','\n集計:\n'+json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
                self.test_text.configure(state='disabled')
                self.root.after(50,self.update_buttons)
        if self.closing and not self.busy and not (self.test_worker and self.test_worker.is_alive()):
            self.root.destroy();return
        self.root.after(80,self.poll)

    @staticmethod
    def open_folder(folder):
        Path(folder).mkdir(parents=True,exist_ok=True);os.startfile(str(folder))

    def close(self):
        self.closing=True;self.stop_test()
        if self.busy:self.status.set('適用処理の終了を待ってから閉じます。')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--smoke-test',action='store_true')
    args=parser.parse_args()
    root=tk.Tk()
    if args.smoke_test:
        import tempfile
        from shutil import copy2
        from mapper_model import BLUETOOTH
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary)
            for name in (WIRELESS,BLUETOOTH):copy2(SETTINGS/name,base/name)
            copy2(SHORTCUT,base/'shortcut.json')
            app=App(root,base,base/'shortcut.json',smoke=True)
            root.withdraw()
            app.assignments['Button8'].set('F24');app.preview()
            if not app.plan or len(app.plan['changes'])!=2:raise RuntimeError('GUI failed to prepare synchronized preview')
            root.after(100,lambda:app.start_test(.5))
            root.after(1800,app.close)
            root.mainloop()
            if not app.last_test or read_json(app.last_test/'summary.json')['error']:raise RuntimeError('Input observer smoke test failed')
            print('GUI preview, synchronized plan and Raw Input registration/save smoke test passed.')
    else:
        App(root);root.mainloop()


if __name__=='__main__':
    main()
