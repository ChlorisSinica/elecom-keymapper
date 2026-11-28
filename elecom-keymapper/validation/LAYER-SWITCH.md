# 通常／サブのモード切替 — 2026-09-11

## 根拠

- [ELECOM公式マニュアル](https://www.elecom.co.jp/support/manual_web/products/type_01/mouseassistant_6/): 「モード切替で割り当て可能な機能数の拡張」。ボタンにモード切替を割り当て、メイン／サブ2つの機能を使用する。
- インストール済み6.1.7の解析コピー `elecom-analysis/decompiled/ReferenceSource.cs`: `SettingFunctionNumber.Mode = 516`。
- `DeviceControlPropertyCollector.cs`: 通常の割り当ては `profile.button.item`、サブは `profile.mode.sub.button.item` を使用。
- `DeviceControl.cs` の `ToggleSettingMode`: Main／Subを交互に変更し `UpdateFilterFunction()` を呼び出す。
- `elecom-analysis/extracted/dist/renderer.js` の `lb.mode` を扱う編集処理: 通常側でモード切替を設定すると同じボタンのサブ側も切替にする。解除するとサブ側を無効に戻す。サブ側への直接の切替機能割り当ては制限する。

## 実装

「基本ボタン」にモード切替（516）を追加。通常側で設定・解除し、同じボタンのサブ側を連動変更する。変更確認・履歴に接続種別とLayerを表示する。サブ側では共有した切替ボタンの上書きを禁止し、通常側で編集する案内を表示する。

画面の0／1は編集対象であり、メーカーアプリで現在動作中のモードとは独立している。現在の動作モードの自動追従は実装していない。

## 検証

自動テスト39件成功。追加したテストは、両Layer・両接続への同時変更と復元、切替解除時のサブ側無効化と他ボタンの保持、サブ側からの共有ボタン上書き拒否を確認する。

既存のブラウザ試験も成功。モード切替の変更確認4項目、一時ファイルへの適用、サブ側の共有ボタンの保護、他ボタンのサブ側F22プレビュー、通常側からの解除を実行した。[変更確認の画面](layer-switch-preview.png)、[ブラウザ試験結果](browser-smoke.json)。

実際のメーカー設定を自動で変更していない。試験は一時ファイルで実行し、実設定・インストール済みキー定義は試験前後のハッシュ一致を確認した。マウスの物理ボタンでのモード切替・サブ側Fキー出力は未確認。
