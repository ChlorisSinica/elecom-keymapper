# EX-GのUSB観測準備

2026-09-11時点。OSはWindows 11 Pro、ビルド26200。

## 確認した接続経路

- 受信機: USB\VID_056E&PID_013D\5&21A5D710&0&12
- 接続先: Port_#0012.Hub_#0002（導入後の列挙時点）
- パス: PCIROOT(80)#PCI(1400)#USBROOT(0)#USB(12)
- 親: USB\ROOT_HUB30\4&33a2c93c&0&0
- コントローラー: Intel USB 3.20 eXtensible Host Controller、PCI VEN_8086 / DEV_7F6E

PnPのHub番号やポート番号は、USBPcapの系統番号・USBアドレスとは別物。
導入後、USBPcapの系統からハブのシンボリックリンクを取得し、Windowsの接続情報のVID/PIDとDeviceAddressを照合した。
現在の対象は **USBPcap2 / USBアドレス6 / ポート12 / VID 056E・PID 013D**。
機器記述子: `12011001000000406e053d01080001020001`。番号は固定せず、GUIは毎回照合する。

## 準備した配布ファイル

USBPcap公式サイトからリンクされるGitHub配布ファイルをダウンロードした。

- ファイル: tools/usbpcap/USBPcapSetup-1.5.4.0.exe
- サイズ: 195040バイト
- SHA-256: 87a7edf9bbbcf07b5f4373d9a192a6770d2ff3add7aa1e276e82e38582ccb622
- Windows Authenticode検証: Valid
- 署名者: Tomasz Moń

USBPcapはユーザーによって導入済み。`USBPcap.sys`がRunning / Startedであり、USBPcapCMDの2系統の列挙を確認した。
`Install-UsbCapture.ps1`の「driver already exists」は未導入を示すエラーではない。
通常権限でのUSBPcapキャプチャーハンドル取得はWindowsエラー5（アクセス拒否）。実記録には管理者起動が必要。
GUI v4に受信機だけのUSB記録を追加した。初回の5秒確認は管理者起動が取り消されて未実行だったが、その後のユーザー実測`sessions/20260911-143406-299407`でUSB記録の開始・保存・停止を確認した。
PCAP 1,026レコード・入力513件を検証し、対象外アドレスと失敗完了は0件。全入力をWindowsのHIDパーサーとRaw Inputで照合した。DPI案内区間の11件は誤クリックと微小移動で、DPI専用の通知は観測していない。
受信機の照合、20件の単体テスト、通常・距離比較GUIの動作確認も完了。最新の確認内容はUSB-VALIDATION.mdと当該セッションのDPI-FINDINGS.mdを参照。

## 次の取得で比較するもの

通常操作（移動・ホイール）、静止、DPI長押し2回、静止を区切って記録する。
充電ケーブルを外してLEDの充電表示を分離し、DPI長押し後のLED1回／2回点滅をメモに保存する。
USB上での受信機の入力転送と、通常のメーカー処理が行う制御転送を対象に、DPI操作に対応した変化を探す。
未知のFeatureコマンドを試しに送る必要はない。

USBPcapはWindowsのUSB要求（URB）を観測する。物理的なバス信号の完全記録、無線区間の記録、マウス内部の実行命令の記録ではない。
現在はドライバーが稼働しており、追加のインストールや再起動は行わない。

## 再確認

`Prepare-UsbCapture.ps1`を実行するとusb-preparation.jsonを更新する。ドライバーやマウスの設定は変更しない。

## 導入用スクリプト

`Install-UsbCapture.ps1`を用意した。準備済みインストーラーのSHA-256とAuthenticode署名を再確認し、Windowsの管理者確認を伴う対話式インストーラーを開く。
ユーザーが実行した時点ではドライバーが既に存在し、再導入をせず終了した。
インストーラーはUSBPcapのドライバー設定を変更する。準備済みファイルの取得だけではキャプチャーは可能にならない。

## GUIでの記録

`Start-Observer.ps1 -Usb` → Windowsの管理者確認 → 「USB＋DPI長押しテスト（50秒）」。
「USB通信の解析」に区間集計を表示し、セッション内にPCAPとバイト列を保存する。
詳細はOBSERVER-README.md。F24のハード割り当てやDPIボタンの書き換えはまだ実現していない。

参照:

- [USBPcap公式配布案内](https://desowin.org/usbpcap/)
- [公式インストーラー](https://github.com/desowin/usbpcap/releases/download/1.5.4.0/USBPcapSetup-1.5.4.0.exe)
- [取得手順](https://desowin.org/usbpcap/tour.html)
- [取得範囲の制限](https://desowin.org/usbpcap/capture_limitations.html)
