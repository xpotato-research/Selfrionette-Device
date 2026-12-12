# 物理仕様の管理案

この文書は管理方針の提案であり、特定の組立版・取付構成・実機受入を確定するものではない。

## 責務境界

既設の `hardware/` を物理仕様と確認済み版別構成の正本とし、各実装が参照する。assembly revisionは構成と確認記録を引く組立版、`device_id` は物理個体の識別子。左右はホストの役割、COM番号は接続先。[責務分担](../docs/architecture/repository-boundaries.md)

Firmwareはwire CH0–6を区別して取得し、v3出力では確認済みのraw極性を一度適用する。settings generationは装置内の[永続設定](../docs/contracts/device-persistent-settings.md)の世代。Device Managerは個体の対応を確認し、ホストはwire→論理軸の並べ替えをhost config revisionで管理する。Simは補正済み入力からロボット座標・動作への写像を担う。

## 版別構成の必須項目

- 組立版、基板版、主要部品、ピン配置・配線、センサと先端部の取付状態、向きの基準。図面は公開承認済みの版を参照。
- wire CH0–6ごとに接続先・位置・感度軸・荷重経路を記す。力を加えられる部位・物理方向、印加時のraw countの増減・補正極性、対応する論理軸・正方向を別欄にし、確認状態と根拠を添える。未知の極性は未設定。

## 変更時の再確認

|変更 | 再確認・操作|
|---|---|
|取付・配線 | 全7chの向きと対応を再確認。組立版・host config revisionを更新し、新しい組立版を装置内設定に反映して次行へ。|
|装置内設定の実変更 | 旧tareは失効。新しいsettings generationと設定内容を読み戻し、無荷重で再tare。個人profileを再検証し、使用姿勢で新しいsession neutralを取得する。|
|操作者・姿勢・握り | 別profileで個人校正し、neutralを再取得する。|
|再接続・reset | 新しい接続では旧tareとneutralは無効。対象と無荷重を確認して明示的にtareを行い、次行へ。|
|tare成功後 | 個人profileの互換性を確認し、使用姿勢に戻ってから別の確認操作でsession neutralを再取得する。互換な永続spanは再利用できる。[入力手順](../docs/operations/normalized-input-consumer.md)|

保存内容が同一（Unchanged）なら、書込みもsettings generationの更新もない。組立版を変更した場合は保存内容も変わる。

## 受入条件

実機で一部位・一方向ずつ荷重を加え、全chの応答で向きと対応を確認する。読戻し・再接続後も個体・設定が一致すること。未確認chがあれば受入を保留。neutralは永続化しない。[設定・個人校正](../docs/architecture/required-setup-calibration.md)
