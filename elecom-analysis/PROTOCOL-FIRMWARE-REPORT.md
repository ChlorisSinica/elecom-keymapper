# EX-G PRO: 設定コマンド・ファームウェア解析

調査日: 2026-09-10。対象: VID 056E / PID 013D、Bluetooth側PID 013E、Mouse Assistant 6.1.7。

最新のUSB実測（2026-09-11 14:34）: `sessions/20260911-143406-299407`で、受信機だけのUSB通信とRaw Inputを同時記録した。ユーザーはDPI長押し計3回と各回のLED反応を確認。
全513件のUSB入力は通常の8バイトマウスレポートで、Windows HIDパーサーとELECOM仮想マウスのRaw Inputが全件一致した。DPI区間の11件は誤クリックの押下・解放2件と微小移動9件。DPI専用通知・制御転送は0件。
通常動作ではDPIスイッチが独立したPC入力として送られない可能性を支持する結果。本体の未公開設定命令やファームウェア変更の可能性は未確定。詳細は同セッションのDPI-FINDINGS.mdとusb-review.json。

最新の訂正（2026-09-11）: 本機のDPI切り替えは長押しが必要。日本語公式説明書に明記されており、ユーザーも長押しでDPIの切り替えとLEDの1回／2回点滅を確認した。英語版の記載だけを参照したGUI v3の短押し案内は誤りだった。これまでの短押しを案内したログを、正常にDPIが切り替わった際の入力記録として扱わない。GUI v3.2で訂正済み。

距離比較20260911-131509-451985の自動判定0.291倍も、Bの移動が区間をまたいだため採用しない。境界をまたぐ連続移動を参考としてまとめるとA=1866、B=1769、A2=1813カウント。左クリックはユーザーの誤操作と確認済み。詳しくはsessions/20260911-131509-451985/DPI-FINDINGS.md。

長押し再測定20260911-133305-544836では、通常操作の移動478件・ホイール52件を仮想マウス経路で確認。長押しを案内した25.010〜45.008秒には観測対象の両経路とも入力0件。長押し案内のmetadataは確認したが、この古いセッションにはLEDメモがない。その後USBPcapが導入され、冒頭の14:34の記録でUSB層まで確認できた。以前のRaw Input結果はsessions/20260911-133305-544836/DPI-FINDINGS.mdを参照。

2026-09-11追記: 実測ログ20260911-123455-364249を再解析した。457件の受信機側マウス通知はすべて24バイト全ゼロで、通常操作257件・DPI区間71件を含む。独自HID入力は0件。通常操作の移動・ホイールが見えていないため、この記録からDPIの無信号や書き換え不可は判定できない。詳細はsessions/20260911-123455-364249/review.md。

旧GUIは受信機のVID/PIDだけを保存しており、PC上のELECOM仮想マウスを除外していた。v2で両経路を区別して保存するよう修正した。入力がメーカー処理によって仮想経路へ移された可能性はあるが、元ログにはその経路がないため未検証。PC側アセンブリの参照タブも追加し、命令バイトと解析対象DLLのハッシュを表示する。実行命令の追跡やマウス内部ファームウェアの解析は行っていない。

2026-09-11再測定: GUI v2の20260911-125206-644647では、通常操作区間にELECOM仮想マウスの移動893件・ホイール41件を確認。受信機側930件は全ゼロだった。実データが仮想経路に現れることは実測できた。DPI区間25.006〜45.009秒は観測対象の両経路とも入力0件。実際にその区間でDPIを操作した前提なら、このRaw Input観測ではDPI操作を識別できない。USB転送や仮想キーボード経路は観測しておらず、本体の書き換え不可を証明するものではない。詳細はsessions/20260911-125206-644647/DPI-FINDINGS.md。

## 結論

1. 観測GUIを作成し、実機のRaw Inputと受信機だけのUSB記録、保存・停止を確認した。DPI長押し・LED反応をユーザーが確認した記録でも、クリック・移動以外のDPI専用通知は観測していない。
2. PC側の管理コードを逆コンパイルし、ネイティブDLLをx64で逆アセンブルした。調べたEX-G向け制御クラスの書き込みメソッドは未実装で、通常の割り当てはWindowsフィルタードライバーへ送られる。
3. マウス／受信機用のファームウェアは取得できていない。公式の配布一覧に対象IDがなく、機器からの読み出しプロトコルも未特定。従って本体の機械語を解析したとは言えない。

「本体に隠された書き換え機能がない」ことの証明ではない。現在のアプリには、それを使う実装が見つからないという結果。

## 2. 設定コマンドの調査

### 実際に使われる経路

DeviceControlPropertyCollector.GetDeviceControlTypeは、機種定義のcontrol_typeがist_pro/g1000なら、それぞれの専用クラスを選ぶ。それ以外のマウスはSwControl。
対象EX-Gの定義はtype=Softで専用hw_device制御定義がなく、既定はcontrol_type=none。

DeviceControlConnectorはSwControlにFilterInstalledDeviceを割り当てる。
このクラスのInitializeはMAPP_MOUSE_HARDWARE_CONFIGをWindows側のInstaller.UpdateHardwareConfigへ渡す。割り当ての更新はStartFilterFunction等へ進む。
ここでのHardwareConfigという名前は、Windowsフィルターがマウスのレポートを解釈する設定を含むものであり、本体のフラッシュへの書き込みを意味しない。

特にFilterInstalledDevice.Write(WriteProperty, object)は常にfalseを返す。
Controlで扱うものも、状態保存／復帰、入力更新、メイン／サブ機能切り替え、PC側ポインター速度切り替えであり、EX-GのDPIスイッチの割り当て変更経路はない。

根拠:
- decompiled/DeviceControlPropertyCollector.cs のGetDeviceControlType
- decompiled/DeviceControl.cs のDeviceControlConnector / FilterInstalledDevice
- decompiled/MacroInputProcess.cs のFunctionInstaller
- decompiled/DeviceSettingReader.cs の既定値

### 他機種向けのDPI・ボタン設定処理

管理コードには以下が存在する。

| 機能 | 確認できた内部処理 | EX-Gへの適用 |
| --- | --- | --- |
| 現在のCPI設定 | SetCurrentCpiVolatileConfig → set_device_temp_config、参照ID 1、値はCPI/100 | 未確認 |
| CPI段階の設定 | SetCpiSwitchVolatileConfig、参照ID 5/6/7、値はCPI/100 | 未確認 |
| ボタン設定 | EditButtonSetting → ボタン／マクロプロファイルAPI | 未確認 |
| 更新 | ota_update / ota_post_update | 本機用の配布ファイル・呼び出し経路なし |

上記のDPI設定はMappHardwareService.ISTProSeries.IISTProHardwareServiceに定義され、IST PRO等の専用制御で使用される。
EX-Gの設定を書き換えて無理にこのクラスへ分類しても、受信機側のプロトコル実装が増えるわけではない。

### ネイティブの逆アセンブル

HardwareService.dllはPE Machine=0x8664、管理コードではないWindows x64ネイティブDLLで、78個のexportを持つ。
HidD_GetFeature / HidD_SetFeatureをimportしている。
HidTransaction.dllは名前に反して.NET管理DLLであり、逆コンパイルした内容は主に機器の接続・切断通知処理。

HardwareService.dllの例:

| export / 処理 | RVA | 調査内容 |
| --- | --- | --- |
| set_device_temp_config | 0x29AB0 | リンク取得・ロック後、0x36A90へ設定IDと値を渡す |
| get_device_information | 0x28870 | 接続情報の初期化・読み出し処理 |
| db_edit_button_function | 0x24A90 | ボタン設定データ処理 |
| ota_update | 0x293F0 | 更新処理のPC側実装 |
| ota_post_update | 0x292F0 | 更新後のPC側処理 |

0x36A90の処理では、0x307という定数をR8Dに、設定の参照IDをスタック引数に設定して0x2DBF0の共通処理を呼び出す。非ゼロの値について2バイトの値を渡し、応答内容と比較する分岐がある。
ここから「0x0307が一時設定に関係する内部コマンド識別子である」という推定はできる。ただしUSB上の完全なパケット構造や、EX-Gが同じ命令を受け付けることは未検証。
ゼロ値は別分岐でフラグ0x40を使い、非ゼロ値の分岐と意味が異なる。未知の機器に試しに送ってよい根拠にはならない。

逆アセンブル結果: native/selected-functions.asm。PEの例外／アンワインド情報で関数境界を取得し、対象関数と直接の呼び出し先を保存した。
全ファームウェアの解析ではなく、PC側DLLの対象関数に絞った静的解析。
この調査ではネイティブ関数を呼び出していない。

## 3. マウス・受信機のファームウェア調査

### 更新ファイルの入手経路

インストール済みmain.jsから公式の更新一覧URLを特定して取得した。

https://dl.elecom.co.jp/support/download/peripheral/mouse/assistant/fw_update_manifest.json

調査時点で記載されていた対象は以下の4件:

- PID 018A: IST PRO
- PID 01A9: ELECOM Bridge G1000
- PID 10FF: ELECOM Bridge E
- PID 01C7: IST PLUS

PID 013D / 013E、およびM-XGx50MBのファームウェアは含まれていなかった。保存した一覧はvendor/fw_update_manifest.json。
現在のこの配布経路に存在しないという結果であり、メーカー内部や別の配布経路にも存在しないことの証明ではない。

インストールフォルダーにあるsnapshot_blob.bin / v8_context_snapshot.binはElectron/V8のファイルであり、マウス用ファームウェアとして扱っていない。

### 基板／CPU型番の確認

メーカーの認証一覧によれば、M-XGS/M/XGL/XL50MBSKBKはFCC ID YWO-M-XGXL50MBS、受信機E01AはYWO-E01Aに対応する。
出典: https://www.elecom.co.jp/global/certification/pdf/US_FCC_ID.pdf

メーカーが認証申請に提出した内部写真の文書を特定した。

- マウス: FCC文書ID 6694739、24ページ。M-XGXL50MBSとM-XGM50MBSの写真を含む。
- 受信機: FCC文書ID 6715327、4ページ。

マウス資料の公開コピー:
https://device.report/m/0389ed25e6c1b090380707d2dfb4fa02aed2d052efdebea82e9e0cbcae2fdf66.pdf

FCCの元URL:
https://apps.fcc.gov/eas/GetApplicationAttachment.html?id=6694739
https://apps.fcc.gov/eas/GetApplicationAttachment.html?id=6715327

文書の存在とメタデータ／抽出テキストは確認できたが、PDFのローカル取得はHTTP 403、画像取得はタイムアウト等になり、基板上のチップ刻印は読めていない。
このためCPUの種類、フラッシュ容量、デバッグ端子、読み出し保護の状態は不明。PC側DLLがx64であることからマウス側CPUを推定することはできない。
また認証時の基板が、手元の製品の基板リビジョンと同じかも未確認。

### 現段階で実施できない解析

本体ファームウェアの命令列、DPIスイッチのGPIO処理、無線レポート生成、受信機のHID出力処理は、解析対象バイナリがないため未解析。
読み出し保護を解除したり、未知のFeatureコマンドを送信したりする操作は行っていない。

次の実質的な分岐は、GUIのDPI操作ログと、機器用ファームウェアの入手または基板上のチップ型番の確認。
GUIで入力が見つかれば通知内容の解析を進められるが、それだけで本体割り当てが可能とは言えない。
入力が見つからない場合は、USBバスでの比較観測により、フィルタードライバーで失われているかを切り分ける必要がある。このPCではUSBPcap/tsharkのコマンド・既定インストール先・USBPcapドライバーは見つからなかった。

## 解析用ツールと再現性

- decompile-pc.ps1: ICSharpCode.Decompiler 10.1.1.8388でインストール済み管理DLLを解析用コピーへ逆コンパイル。
- inspect_native.py: pefile / CapstoneでPEヘッダー、import/export、関数先頭を解析。
- trace_native.py: 対象ネイティブ関数の境界に従って逆アセンブル。
- observer_gui.py / observer_capture.py / observer_data.py: 標準ライブラリのみで動く観測GUI。

解析ライブラリはワークスペース内のtoolsに配置。インストール済みMouse Assistant、設定プロファイル、Windowsドライバー、マウス／受信機のファームウェアは変更していない。
