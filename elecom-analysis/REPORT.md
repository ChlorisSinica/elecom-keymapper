# EX-G PRO / Mouse Assistant 6 調査結果

調査日: 2026-09-09。対象: このPCに接続中のUSB受信機とインストール済みMouse Assistant 6.1.7。

## 結論

- 本体保存によってマウス単体からF24を送信する方法は、今回確認した仕様・実装からは見つからなかった。
- メーカーのWindows側ドライバーにF24を渡すための変換処理は存在する。
- F13〜F24を通常の登録経路で使えない直接の原因は、アプリ側の入力マップと、そのマップを流用した設定検証にある。
- 追加調査で、アプリの許可リストやバイナリを変更せず、既存のプリセット定義へF13〜F24を追加する経路を確認した。メーカーDLLで12キーすべての読み取り・変換を検証済み。本体保存にはならず、実機の押下・解放・保持は未検証。

## 機器の特定

PnP情報: VID 056E / PID 013D。
メーカーのdevice_setting.jsonでは M-XGx50MB、EX-G PRO、wireless、8ボタン、チルトあり、type: Soft。
この識別情報だけでは本体サイズ・色までは区別できない。
同一機種のBluetooth接続IDはVID 056E / PID 013Eとして登録されている。

デバイス定義のkeyboard/feature配列は空。ただしこれはMouse Assistantが利用する定義であり、USB機器の全機能が存在しない証明ではない。

実際のPnP列挙にはマウス、コンシューマー制御、システム制御、ベンダー独自コレクションがあり、この受信機に属するキーボードは列挙されていなかった。
Raw Input経由で取得できたHID能力はhid-caps.jsonに保存。Col06は17バイトの入出力レポートを持つ。未解読のベンダー独自通信があるため、隠されたファームウェア機能が絶対にないとは断定しない。
Raw Input列挙はPnPの全コレクションを網羅するものではない。

公式マニュアルはハードウェアモードを本体へのプロファイル保存と説明し、対応機種としてIST PRO M-ITP10MRシリーズを記載している。EX-G PROはその一覧にない。
https://www.elecom.co.jp/support/manual_web/products/type_01/mouseassistant_6/

## F24が拒否される場所

インストール済みresources/app.asarから解析用コピーを展開し、dist/main.jsとdist/renderer.jsを調査。

1. KB_F13〜KB_F24の文字列定義が存在。
2. HIDキー変換表にはF13=104 (0x68)からF24=115 (0x73)の対応が存在。
3. しかしキーボード入力マップにはF1〜F12しかなく、F13〜F24の項目がない。
4. main.jsの許可集合viはnew Set(li.values())でその入力マップから生成される。
5. キー設定の検証はDown/Upなどの命令のキー名がviに存在するか確認する。
6. 不正とされたキー設定はfix処理で配列から除去される。

実際の定数・入力マップ・検証関数のみを独立したNode.js VMで実行した結果:

| キー | 入力マップ | 設定検証 | コピー上の許可リスト修正後 |
| --- | --- | --- | --- |
| F12 | あり | 通過 | 通過 |
| F13 | なし | 拒否 | 通過 |
| F24 | なし | 拒否 | 通過 |

したがって、カスタムキー列へF24を書くだけでは通常のアプリ検証を通過しない。設定画面で別マウスからF24を入力しても、この入力マップ経由では受け付けられない。後の調査で確認したプリセット番号経由の設定は、このカスタムキー検証を使用しない。
アプリ全体を修正して動作確認したものではない。

## Windows側の変換処理

MacroInputProcess.dllのKeyTypeConverter.KeyNameToDriverFuncMapを読み取った結果:

| 設定キー名 | ドライバー向け機能名 | 内部数値 |
| --- | --- | --- |
| KB_F12 | KEY_F12 | 8315 |
| KB_F13 | KEY_F13 | 8316 |
| KB_F24 | KEY_F24 | 8327 |

MultiInputConverter.ToMappFunctionConfigDataにDown/Upのキー列を渡す純粋な配列変換も実行し、F13/F24が対応する値を含む設定配列になることを確認。結果はbackend-conversion.json。
これらの内部数値はUSB HID UsageでもWindowsのVK番号でもなく、ユーザー設定のfunction.numberにそのまま書けると確認した値でもない。
実際のドライバーへの設定送信やキー生成は行っていないため、ドライバーでの実動作までは証明していない。

## 設定の保存先

`%LOCALAPPDATA%\Programs\ELECOM\MouseAssistant\vid056e_pid013d_rev0000.json`

現在はBluetooth側との同期が有効。既存のプロファイルにはCopy/Paste等の割り当てがあり、Button8はDisable。
調査中にこれらの設定は変更していない。

## 次に検証するなら

メーカーのWindows側ドライバーによる割り当ても要件を満たす場合、`../elecom-keymapper/Start-KeyMapper.ps1` のブラウザGUIでプリセット定義追加とボタン設定を行える。`shortcut/shortcut.json` の既存high_order=255グループへlow_order=109〜120を追加する方式。DLL・EXE・app.asarの書き換えは実装していない。詳細は `../elecom-keymapper/README.md`。現在の割り当てと実際の入力を別々に確認できる。
アプリ再起動後の設定保持、F24のDown/Upが物理ボタンに追従すること、押しながらホイールを回したときのAHK認識を実機で確認する必要がある。
これはXButtonをAHKで変換する方式とは異なるが、PC側のソフト／ドライバーに依存する。
本体単体でのF24出力が必須なら、この候補は要件を満たさない。

## 再現用ファイル

- inspect_asar.py: インストール済みアーカイブからワークスペースに解析用JSコピーを展開。
- check-key-validation.cjs: 独立したVM内で入力マップと検証関数を確認。
- check-backend.ps1: 変換表を読み、ドライバーに接続しない配列変換を実行。
- hid_caps.py: Raw InputとHidP_GetCapsでHID能力を照会。デバイスへのレポート書き込みは行わない。

インストール済みアプリ、ドライバー、既存プロファイル、マウス／受信機のファームウェアは変更していない。
