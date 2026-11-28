"""EX-G observation console. Python standard library only; Windows required."""
import argparse
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tkinter as tk
from tkinter import ttk
import webbrowser

from observer_capture import Observer
from observer_data import SOURCE_LABELS, classify_source
from observer_static import load_static

ROOT = Path(__file__).resolve().parent
MANUAL_URL = 'https://www.elecom.co.jp/support/manual_web/products/type_01/m-xgx50mbsk/'


class App:
    def __init__(self, root, log_base=None):
        self.root = root
        root.title('EX-G Observer v4 — USB通信とDPI長押しの観測')
        root.geometry('1180x800')
        root.minsize(960, 650)
        root.configure(bg='#eef2f6')
        self.messages = queue.Queue(maxsize=2000)
        self.log_base = log_base or ROOT / 'sessions'
        self.worker = None
        self.latest = None
        self.closing = False
        self.item_ids = []
        self.status = tk.StringVar(value='待機中 — 記録するモードを選んでください')
        self.instruction = tk.StringVar(value='「DPIテスト」で、静止 → 通常操作 → DPI長押しを観測します。USB-C充電ケーブルは外してください。')
        self.metrics = tk.StringVar(value='経過 0.0秒    マウス 0    ボタン変化 0    ホイール 0    HID 0')
        self.path_label = tk.StringVar(value=str(ROOT / 'sessions'))
        self.show_motion = tk.BooleanVar(value=False)
        self.mark_text = tk.StringVar(value='DPI操作の目印')
        self.duration = tk.StringVar(value='300')
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', font=('Yu Gothic UI', 10))
        style.configure('TFrame', background='#eef2f6')
        style.configure('TLabel', background='#eef2f6', foreground='#172c40')
        style.configure('Title.TLabel', font=('Yu Gothic UI', 22, 'bold'))
        style.configure('Hint.TLabel', foreground='#526577')
        style.configure('Accent.TButton', font=('Yu Gothic UI', 11, 'bold'), padding=(16, 10))
        style.configure('TButton', padding=(10, 7))
        style.configure('Treeview', rowheight=27, font=('Consolas', 10))
        style.configure('Treeview.Heading', font=('Yu Gothic UI', 10, 'bold'))
        body = ttk.Frame(root, padding=20)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='EX-G Observer', style='Title.TLabel').pack(anchor='w')
        ttk.Label(body, text='EX-G PRO · 無線受信機 056E:013D · 入力観測と時刻付きログ', style='Hint.TLabel').pack(anchor='w', pady=(0, 14))
        distance_controls = ttk.Frame(body)
        distance_controls.pack(fill='x', pady=(0, 8))
        self.distance_button = ttk.Button(distance_controls, text='DPI距離比較（75秒）', style='Accent.TButton', command=lambda: self.start(distance_test=True))
        self.distance_button.pack(side='left')
        ttk.Label(distance_controls, text='USB-C充電ケーブルを外し、机に5cmの目印を用意してください。').pack(side='left', padx=12)
        ttk.Button(distance_controls, text='公式のボタン図', command=lambda: webbrowser.open(MANUAL_URL)).pack(side='right')
        usb_controls = ttk.Frame(body)
        usb_controls.pack(fill='x', pady=(0, 8))
        self.usb_button = ttk.Button(usb_controls, text='USB＋DPI長押しテスト（50秒）', style='Accent.TButton',
                                     command=lambda: self.start(True, usb_capture=True))
        self.usb_button.pack(side='left')
        self.admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        if not self.admin:
            ttk.Button(usb_controls, text='USB用GUIを管理者で開く', command=self.open_usb_admin).pack(side='left', padx=8)
        ttk.Label(usb_controls, text='USB記録: 管理者で利用可能' if self.admin else 'USB記録にはWindowsの管理者確認が必要です。').pack(side='left', padx=8)
        controls = ttk.Frame(body)
        controls.pack(fill='x')
        self.guide_button = ttk.Button(controls, text='DPI長押しテスト（50秒）', style='Accent.TButton', command=lambda: self.start(True))
        self.guide_button.pack(side='left')
        self.start_button = ttk.Button(controls, text='自由に記録', command=lambda: self.start(False))
        self.start_button.pack(side='left', padx=8)
        ttk.Combobox(controls, textvariable=self.duration, values=('60', '120', '300', '600'), state='readonly', width=5).pack(side='left')
        ttk.Label(controls, text='秒で自動停止').pack(side='left', padx=6)
        self.stop_button = ttk.Button(controls, text='停止して保存', state='disabled', command=self.stop)
        self.stop_button.pack(side='left', padx=8)
        ttk.Button(controls, text='ログを開く', command=self.open_logs).pack(side='right')
        ttk.Label(body, textvariable=self.status, font=('Yu Gothic UI', 12, 'bold')).pack(anchor='w', pady=(16, 6))
        self.guide_label = tk.Label(body, textvariable=self.instruction, font=('Yu Gothic UI', 13),
                                    bg='#dcecf6', fg='#143953', padx=14, pady=12, anchor='w', justify='left', wraplength=1060)
        self.guide_label.pack(fill='x')
        ttk.Label(body, textvariable=self.metrics).pack(anchor='w', pady=10)
        tabs = ttk.Notebook(body)
        tabs.pack(fill='both', expand=True)
        event_tab = ttk.Frame(tabs, padding=8)
        device_tab = ttk.Frame(tabs, padding=8)
        result_tab = ttk.Frame(tabs, padding=8)
        static_tab = ttk.Frame(tabs, padding=8)
        usb_tab = ttk.Frame(tabs, padding=8)
        distance_tab = ttk.Frame(tabs, padding=8)
        tabs.add(event_tab, text='入力と目印')
        tabs.add(device_tab, text='機器・観測経路')
        tabs.add(result_tab, text='解析結果')
        tabs.add(usb_tab, text='USB通信の解析')
        tabs.add(distance_tab, text='距離比較・LEDメモ')
        tabs.add(static_tab, text='PC側アセンブリ')
        mark = ttk.Frame(event_tab)
        mark.pack(fill='x', pady=(0, 8))
        ttk.Entry(mark, textvariable=self.mark_text, width=28).pack(side='left')
        self.marker_button = ttk.Button(mark, text='目印を記録', state='disabled', command=self.marker)
        self.marker_button.pack(side='left', padx=8)
        ttk.Checkbutton(mark, text='移動も画面表示', variable=self.show_motion).pack(side='right')
        table = ttk.Frame(event_tab)
        table.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(table, columns=('time', 'phase', 'source', 'kind', 'detail'), show='headings', selectmode='browse')
        for key, label, width in [('time', '秒', 80), ('phase', '区間', 85), ('source', '経路', 165), ('kind', '種類', 80), ('detail', '入力 / HIDバイト差分', 590)]:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, stretch=key == 'detail')
        scroll = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.tree.tag_configure('phase', background='#dcecf6')
        self.tree.tag_configure('marker', background='#fff0cd')
        self.devices = self.text_panel(device_tab)
        self.results = self.text_panel(result_tab)
        self.usb_results = self.text_panel(usb_tab)
        self.set_text(self.usb_results, '「USB＋DPI長押しテスト」でUSB通信とRaw Inputを同時に保存します。\n'
                      '受信機のVID/PIDとUSBアドレスを毎回照合し、この受信機だけを記録します。\n'
                      '記録中は受信機を抜き差ししないでください。\n\n'
                      '通常操作 → 静止 → DPI長押し2回を案内します。終了後、LEDメモも保存してください。\n'
                      'USB制御要求・入力レポートのバイト列を区間別に解析します。マウス内部の命令実行の記録ではありません。')
        self.set_text(self.devices, '観測開始時に実機のHID情報を取得します。\n\n受信機に加えて、ELECOMドライバーの仮想マウス・独自HID出力を別経路として記録します。\nキーボード経路は記録しません。\n\nこれはWindows Raw Inputの観測です。USBバス全体やFeature通信は記録しません。\nELECOM仮想出力は、マウス本体からの直接出力とは限りません。')
        self.set_text(self.results, '記録を停止すると区間別の件数とログ保存先を表示します。\n無信号だけで「DPIボタンは変更不可」とは判定しません。')
        self.build_static_tab(static_tab)
        self.build_distance_tab(distance_tab)
        ttk.Label(body, text='全入力をJSONLに保存。画面の移動表示は間引きます。機器への設定書き込みは行いません。', style='Hint.TLabel').pack(anchor='w', pady=(10, 2))
        ttk.Label(body, textvariable=self.path_label, style='Hint.TLabel').pack(anchor='w')
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(80, self.poll)

    @staticmethod
    def text_panel(parent):
        text = tk.Text(parent, wrap='word', font=('Yu Gothic UI', 11), bg='#ffffff', fg='#172c40', relief='flat', padx=12, pady=12)
        text.pack(fill='both', expand=True)
        text.configure(state='disabled')
        return text

    @staticmethod
    def set_text(widget, text):
        widget.configure(state='normal')
        widget.delete('1.0', 'end')
        widget.insert('end', text)
        widget.configure(state='disabled')

    def build_static_tab(self, parent):
        ttk.Label(parent, text='PC側DLLの保存済み解析：アドレス / 命令バイト / x64アセンブリ', font=('Yu Gothic UI', 11, 'bold')).pack(anchor='w')
        ttk.Label(parent, text='これは静的解析です。ボタン操作時の実行履歴や、マウス内部の命令列を記録したものではありません。', wraplength=1050).pack(anchor='w', pady=6)
        self.static_status = tk.StringVar()
        ttk.Label(parent, textvariable=self.static_status, wraplength=1050).pack(anchor='w', pady=4)
        controls = ttk.Frame(parent)
        controls.pack(fill='x', pady=6)
        self.static_selection = tk.StringVar()
        self.static_picker = ttk.Combobox(controls, textvariable=self.static_selection, state='readonly', width=80)
        self.static_picker.pack(side='left', fill='x', expand=True)
        self.static_picker.bind('<<ComboboxSelected>>', lambda _: self.show_static_function())
        ttk.Button(controls, text='再読込', command=self.reload_static).pack(side='left', padx=8)
        ttk.Button(controls, text='解析レポート', command=lambda: os.startfile(str(ROOT / 'PROTOCOL-FIRMWARE-REPORT.md'))).pack(side='left')
        self.static_text = self.text_panel(parent)
        self.static_text.configure(font=('Consolas', 10))
        self.static_sections = {}
        self.reload_static()

    def reload_static(self):
        try:
            metadata, self.static_sections = load_static(ROOT)
            match = metadata['installed_source_matches']
            state = '現在のDLLと一致' if match else ('現在のDLLとは不一致' if match is False else '現在のDLLは未確認')
            self.static_status.set(f"HardwareService.dll · {metadata['architecture']} · {state}\nSHA-256: {metadata['source_sha256']}\nEX-Gへの適用は未確認。本体ファームウェアは未取得。入力時刻と実行命令の対応付けはしていません。")
            choices = list(self.static_sections)
            self.static_picker.configure(values=choices)
            if self.static_selection.get() not in self.static_sections:
                self.static_selection.set(choices[0] if choices else '')
            self.show_static_function()
        except (OSError, ValueError, KeyError) as exc:
            self.static_sections = {}
            self.static_picker.configure(values=())
            self.static_status.set(f'保存済みアセンブリを表示できません: {exc}')
            self.set_text(self.static_text, '入力の観測はこの参照機能と独立して利用できます。')

    def show_static_function(self):
        self.set_text(self.static_text, self.static_sections.get(self.static_selection.get(), '対象関数を選んでください。'))

    def build_distance_tab(self, parent):
        canvas = tk.Canvas(parent, bg='#eef2f6', highlightthickness=0)
        scroll = ttk.Scrollbar(parent, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        content = ttk.Frame(canvas)
        item = canvas.create_window((0, 0), window=content, anchor='nw')
        content.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(item, width=event.width))
        parent = content
        text = ('USB-C充電ケーブルを外してください。無線受信機は接続したまま測定します。\n'
                '机に定規などで5cmの目印を付け、測定中はこのEX-Gだけを動かしてください。\n'
                'A：右へ5cm → DPIスイッチを長押し → 持ち上げて開始位置へ戻す → B：右へ5cm\n'
                '→ DPIスイッチをもう1回長押し → 持ち上げて戻す → A2：右へ5cm、の順に案内します。\n'
                '各測定区間では戻さず、着いたら静止してください。測定の間の「戻す」区間で位置を直します。\n\n'
                '公式図の⑩がポインター速度切替スイッチです。長押しで1000／2000 DPIを切り替えます。LEDが反応したら離してください。\n'
                '上面のLED⑨は、1回点滅＝1000 DPI、2回点滅＝2000 DPI。無線接続では白色です。\n'
                '充電中にもLEDがゆっくり点滅するため、充電ケーブルを外して切り替えの反応を確認します。\n'
                '旧版の短押し案内は誤りでした。日本語公式説明書で長押しの条件を確認して修正しています。\n\n'
                '以下はテスト終了後に入力・保存してください。移動量は「解析結果」に自動表示されます。')
        instructions = ttk.Label(parent, text=text, wraplength=900, justify='left')
        instructions.pack(anchor='w', pady=(0, 12))
        content.bind('<Configure>', lambda event: (instructions.configure(wraplength=max(400, event.width-20)), canvas.configure(scrollregion=canvas.bbox('all'))))
        form = ttk.Frame(parent)
        form.pack(fill='x')
        self.led_b = tk.StringVar(value='未確認')
        self.led_a2 = tk.StringVar(value='未確認')
        self.presses_confirmed = tk.BooleanVar(value=False)
        choices = ('未確認', '点滅なし', '1回点滅', '2回点滅', 'その他')
        for label, variable in (('1回目を押した後のLED', self.led_b), ('2回目を押した後のLED', self.led_a2)):
            ttk.Label(form, text=label).pack(side='left', padx=(0, 5))
            ttk.Combobox(form, textvariable=variable, values=choices, state='readonly', width=10).pack(side='left', padx=(0, 15))
        ttk.Checkbutton(parent, text='案内区間でDPIスイッチを各1回、計2回長押しして離した', variable=self.presses_confirmed).pack(anchor='w', pady=8)
        self.save_observation_button = ttk.Button(parent, text='この記録にLEDメモを保存', state='disabled', command=self.save_observations)
        self.save_observation_button.pack(anchor='w')
        self.observation_status = tk.StringVar(value='保存先は、画面下部に表示される直近のログです。')
        ttk.Label(parent, textvariable=self.observation_status, wraplength=1050).pack(anchor='w', pady=8)

    def save_observations(self):
        if not self.latest or (self.worker and self.worker.is_alive()):
            return
        data = dict(recorded_utc=datetime.now(timezone.utc).isoformat(), source='user observation',
                    first_press_led=self.led_b.get(), second_press_led=self.led_a2.get(),
                    two_long_presses_reported=self.presses_confirmed.get())
        try:
            path = self.latest / 'observations.json'
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            self.observation_status.set('LEDメモを保存しました: ' + str(path))
        except OSError as exc:
            self.observation_status.set('保存できません: ' + str(exc))

    def open_usb_admin(self):
        executable = Path(sys.executable).with_name('pythonw.exe')
        if not executable.is_file():
            executable = Path(sys.executable)
        shell = ctypes.windll.shell32.ShellExecuteW
        shell.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        shell.restype = ctypes.c_void_p
        result = shell(None, 'runas', str(executable), subprocess.list2cmdline([str(ROOT / 'observer_gui.py')]), str(ROOT), 1)
        if not result or result <= 32:
            self.status.set('管理者での起動が完了しませんでした。Windowsの確認をキャンセルした場合は再度起動できます。')
        else:
            self.status.set('別ウィンドウでUSB用GUIを開きました。そちらのUSBテストを開始してください。')

    def start(self, guided=False, duration=None, distance_test=False, usb_capture=False):
        if self.worker and self.worker.is_alive():
            return
        self.tree.delete(*self.tree.get_children())
        self.item_ids.clear()
        self.status.set('対象機器と観測経路を確認中…')
        self.usb_button.configure(state='disabled')
        if usb_capture:
            self.set_text(self.usb_results, '受信機を照合し、USB記録を準備しています…')
        self.guide_button.configure(state='disabled')
        self.distance_button.configure(state='disabled')
        self.save_observation_button.configure(state='disabled')
        self.led_b.set('未確認')
        self.led_a2.set('未確認')
        self.presses_confirmed.set(False)
        self.observation_status.set('記録終了後にLEDメモを保存できます。')
        self.start_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.marker_button.configure(state='normal')
        self.worker = Observer(self.messages, self.log_base, guided, duration or int(self.duration.get()), distance_test=distance_test, usb_capture=usb_capture)
        self.worker.start()

    def stop(self):
        if self.worker:
            self.worker.stop_requested.set()
            self.status.set('停止・ログ保存中…')

    def marker(self):
        text = self.mark_text.get().strip()[:200]
        if self.worker and self.worker.is_alive() and text:
            self.worker.commands.put(text)

    def open_logs(self):
        folder = self.latest or ROOT / 'sessions'
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(str(folder))

    def show_row(self, row):
        if row['kind'] == 'mouse' and not row['button_flags'] and not self.show_motion.get():
            return
        path = row.get('path', '')
        match = re.search(r'col\d+', path, re.I)
        route = row.get('source') or classify_source(path)
        source = SOURCE_LABELS.get(route, '操作案内')
        if match:
            source += ' ' + match.group(0)
        detail = row.get('detail', '')
        if row['kind'] == 'hid':
            detail += '    Δ ' + row.get('byte_diff', '')
        values = (f"{row.get('seconds', 0):.3f}", row.get('phase', ''), source, row['kind'], detail)
        item = self.tree.insert('', 'end', values=values, tags=(row['kind'],))
        self.item_ids.append(item)
        if len(self.item_ids) > 800:
            self.tree.delete(self.item_ids.pop(0))
        self.tree.see(item)

    def poll(self):
        for _ in range(300):
            try:
                row = self.messages.get_nowait()
            except queue.Empty:
                break
            kind = row['kind']
            if kind == 'ready':
                self.latest = Path(row['folder'])
                self.path_label.set(str(self.latest))
                lines = ['観測対象: EX-G PRO / VID 056E・PID 013D と ELECOM仮想出力', '観測層: Windows Raw Input', '']
                for interface in row['interfaces']:
                    caps = interface.get('caps')
                    if caps:
                        match = re.search(r'col\d+', interface['path'], re.I)
                        label = match.group(0) if match else interface['path']
                        route = SOURCE_LABELS.get(classify_source(interface['path']), '経路不明')
                        lines.append(f"{route} {label}  Usage {caps['page']:04X}:{caps['usage']:04X}  Input {caps['input_bytes']} / Output {caps['output_bytes']} / Feature {caps['feature_bytes']} バイト")
                lines += ['', 'Feature専用経路は入力イベントとして届きません。', '通常のRaw Inputボタンフラグは5ボタンまで。6〜8ボタンの観測はメーカーの処理と独自HID経路に依存します。', '無信号はUSBバス上で無通信であることや、ファームウェアの変更不可を証明しません。']
                self.set_text(self.devices, '\n'.join(lines))
            elif kind == 'usb_ready':
                self.set_text(self.usb_results, row['detail'] + '\nRaw Inputと同時記録中です。解析結果は終了後に表示します。')
            elif kind == 'phase':
                self.instruction.set(row['detail'])
                self.show_row(row)
            elif kind == 'stats':
                counts = row['counts']
                self.status.set(f"記録中 · {row['phase']} · この区間の残り {row['remaining']:.0f}秒")
                self.metrics.set(f"経過 {row['seconds']:.1f}秒    マウス {counts.get('mouse', 0)}    移動 {counts.get('motion', 0)}    ホイール {counts.get('wheel', 0)}    全ゼロ {counts.get('zero_payload', 0)}    HID {counts.get('hid', 0)}    画面省略 {row['gui_omitted']}")
                if row.get('usb_bytes') is not None:
                    self.metrics.set(self.metrics.get() + f"    USB {row['usb_bytes']/1024:.1f} KB")
            elif kind == 'error':
                self.status.set(row['detail'])
                self.set_text(self.results, row['detail'])
                if self.worker and self.worker.usb_requested:
                    self.set_text(self.usb_results, row['detail'])
            elif kind == 'finished':
                self.status.set(row['reason'])
                self.instruction.set('記録を終了しました。「解析結果」で区間ごとの件数を確認できます。')
                self.guide_button.configure(state='normal')
                self.usb_button.configure(state='normal')
                self.distance_button.configure(state='normal')
                self.start_button.configure(state='normal')
                self.stop_button.configure(state='disabled')
                self.marker_button.configure(state='disabled')
                if row['folder']:
                    self.latest = Path(row['folder'])
                    self.path_label.set(str(self.latest))
                    report = self.latest / 'analysis.md'
                    if report.exists():
                        self.set_text(self.results, report.read_text(encoding='utf-8'))
                    usb_report = self.latest / 'usb-analysis.md'
                    if usb_report.exists():
                        self.set_text(self.usb_results, usb_report.read_text(encoding='utf-8'))
                    metadata_path = self.latest / 'metadata.json'
                    if metadata_path.is_file():
                        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
                        self.save_observation_button.configure(state='normal' if metadata.get('test_mode') in ('distance', 'dpi_signal') else 'disabled')
            else:
                self.show_row(row)
        if self.closing and (not self.worker or not self.worker.is_alive()):
            self.root.destroy()
            return
        self.root.after(80, self.poll)

    def close(self):
        self.closing = True
        self.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--smoke-test', action='store_true')
    parser.add_argument('--smoke-test-distance', action='store_true')
    parser.add_argument('--smoke-test-usb', action='store_true')
    args = parser.parse_args()
    root = tk.Tk()
    smoke = args.smoke_test or args.smoke_test_distance or args.smoke_test_usb
    if args.smoke_test_distance:
        # Exercise every phase without requiring physical movement or DPI presses.
        import observer_capture
        observer_capture.DISTANCE_GUIDE = tuple((key, .08, text) for key, _, text in observer_capture.DISTANCE_GUIDE)
    app = App(root, ROOT / 'validation-sessions' if smoke else None)
    if smoke:
        # Exercise Tk callbacks, actual registration, markers and orderly save/close.
        root.withdraw()
        root.after(100, lambda: app.start(distance_test=True) if args.smoke_test_distance else app.start(False, duration=5 if args.smoke_test_usb else 2, usb_capture=args.smoke_test_usb))
        if args.smoke_test_distance:
            root.after(1800, app.save_observations)
        else:
            root.after(800, app.marker)
        root.after(10000 if args.smoke_test_usb else 4000, app.close)
    root.mainloop()
    if smoke:
        if not app.static_sections:
            raise RuntimeError('GUI smoke test failed to load static disassembly')
        if not app.latest or not (app.latest / 'summary.json').exists():
            raise RuntimeError('GUI smoke test failed to save a session')
        summary = json.loads((app.latest / 'summary.json').read_text(encoding='utf-8'))
        if args.smoke_test_distance:
            if summary.get('distance_comparison') is None or not (app.latest / 'observations.json').is_file():
                raise RuntimeError('Distance smoke test failed to save comparison and observations')
        if summary['stop_reason'].startswith('エラー'):
            raise RuntimeError(summary['stop_reason'])
        if args.smoke_test_usb:
            usb_summary = json.loads((app.latest / 'usb-summary.json').read_text(encoding='utf-8'))
            if usb_summary['errors'] or usb_summary['outside_target_records']:
                raise RuntimeError(str(usb_summary['errors']))
            (ROOT / 'validation-sessions/usb-gui-smoke-result.json').write_text(json.dumps(dict(
                passed=True, session=str(app.latest), records=usb_summary['total_records'],
                pcap_sha256=usb_summary['pcap_sha256']), indent=2), encoding='utf-8')
        print('GUI smoke test passed:', app.latest)


if __name__ == '__main__':
    main()
