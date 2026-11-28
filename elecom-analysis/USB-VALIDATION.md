# GUI v4 / USB観測の確認状況

2026-09-11。USBPcapは導入済みで稼働している。再インストールは不要。

## 完了

- Windowsが列挙時に取得したUSB機器記述子のVID 056E / PID 013Dと、USBPcap側のハブ情報を照合。
- 現在の受信機はUSBPcap2、USBアドレス6、ポート12。起動ごとに再照合する実装で、番号は固定しない。
- 対象アドレスだけのフィルター、PCAPの境界・長さ・転送方向、要求と完了、制御要求の対応、区間集計、壊れたログと対象外アドレスの検出を含む20件の単体テストが成功。
- 通常GUI: validation-sessions/20260911-142430-090720。Raw Input登録、目印、保存、終了、PC側アセンブリ参照の読込が成功。
- 距離比較GUI: validation-sessions/20260911-142721-604392。短縮した案内区間、集計、LEDメモの保存が成功。
- 非管理者によるUSBPcap記録用ハンドルの取得は、Windowsエラー5（アクセス拒否）になることを確認。

## 実機USB記録を確認

5秒間のUSB記録を検証するvalidate_usb_observer.pyを管理者として起動しようとしたが、Windowsから「この操作はユーザーによって取り消されました」と返った。
その後、ユーザーがGUI v4で取得した`sessions/20260911-143406-299407`を再解析し、実機での開始・記録・停止を確認した。
PCAPは48,246バイト・1,026レコード。対象受信機の成功した入力513件で、全件がELECOM仮想マウスのRaw Inputと一致した。対象外アドレス・失敗完了・再デコード不一致は0件。
全513件についてWindows HIDパーサーでも解読し、通常のマウス入力であることを確認した。DPI案内区間の11件は左クリック2件と微小移動9件。詳細は当該セッションのDPI-FINDINGS.mdとusb-review.json。
ユーザーは長押しを計3回行い、各回のLED点滅を確認した。DPI専用通知と制御転送は観測していない。
過去の`validation-sessions/usb-validation-run.json`は5秒テストの起動キャンセルという履歴であり、現在の実機記録結果を表すものではない。

管理者起動での確認:

```powershell
cd C:\myApp\pc-setup\elecom-analysis
.\Start-Observer.ps1 -Usb
```

Windowsの管理者確認後、「USB＋DPI長押しテスト（50秒）」で記録できる。
USBの準備に失敗したら案内を開始せず理由を表示する。途中でUSB記録が止まった場合もセッションをエラーとして終了する。
USB-C充電ケーブルは外し、受信機は接続したままにする。終了後、LEDメモを保存する。

物理操作を伴わない5秒間の確認のみを行う場合は、管理者のPowerShellで以下を実行する:

```powershell
python .\validate_usb_observer.py
Get-Content -Encoding UTF8 .\validation-sessions\usb-validation-run.json
```

## 解析対象の区別

- PC側DLLの機械語・アセンブリは既存タブから参照できる静的解析。
- 今回追加したPCAPはUSBの要求と完了、および通信ペイロードの保存。実行されたアセンブリ命令の記録ではない。
- マウス本体のファームウェアは未取得。DPIボタンの再割り当てや、本体からのF24出力は未実現。

根拠となる仕様:

- [USBPcapの形式](https://desowin.org/usbpcap/captureformat.html)
- [USBPcap 1.5.4.0のIOCTLと構造体](https://github.com/desowin/usbpcap/blob/1.5.4.0/USBPcapDriver/include/USBPcap.h)
- [MicrosoftのUSB接続情報](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/usbioctl/ns-usbioctl-_usb_node_connection_information_ex)
