---
status: canonical
owner: firmware
last_verified: 2026-12-12
---
# 品質付き opt-in protocol 3

v2 の `info` / `vector` / `tare` / `provision` は互換経路として残す。
v2 の値は加工済み・品質不明であり個人校正には使用できない。
115200 baud、ASCII、LF 区切り。数字は符号なし十進数（count は符号付き）、
request は 1..4294967295。command payload 上限87 bytes、frame 上限511 bytes。
現行firmwareの有効なcommand shapeは最大87 bytes（`settings3`の最大値）で、
より長い受信lineはboundedな`command_too_long` warningで拒否する。v2 commandは63 bytesまで。
不正・余分なfield・範囲外・未対応commandは副作用なしで拒否する。

## Command / reply

```text
info3,<request>
info3,<request>,<version>,<source40>,sparkfun_promicro16,atmega32u4,16000000,<srn-ID|unprovisioned>,<generation>,<assembly>,<known>,<negative>,<tare_epoch>,<tare_valid>
stream3,<request>,<session>,<0|1>
ok3,<request>,stream,<session>
settings3,<request>,<srn-ID>,<expected_generation>,<assembly>,<known>,<negative>
ok3,<request>,settings,<actual_generation>
tare3,<request>,<srn-ID>,<expected_generation>
ok3,<request>,tare,<changed_epoch>
error3,<request>,<token>
```

`info3` は上記機能への明示capability。source はimage内の40桁 lowercase Git SHA。
generation=0 / assembly=0 / known=0 は未設定。破損journalは info で正常設定と偽らず error。
settings は schema 1 journal のstage/readback/commit後だけ応答。同値は書込みなし。
hostは応答requestと対象IDを照合し、info再読でgeneration・全設定を確認する。
provision はv2の既存一回限りのtransactionで、明示確認後OS RNG生成IDを使う。

stream開始時のsessionはhostが選ぶ非ゼロchallenge。新しいchallengeはsequenceを0へ戻し、
session tareを失効する。同じchallengeへのstartはactive中なら冪等、stop後ならpauseからの
resumeであり、sequenceと成功済みtareを保持する。resume時はpause中のfresh/rejected状態を
捨て、resume処理後に取得した読み取りだけをfreshとして出力する。tare中のsame-challenge
resumeもtareをcancelしない。challenge変更は進行中tareをcancelし、成功済みtareも失効する。
hostはboundedなtare pause/resumeで同じchallengeを使い、再接続時は新しいchallengeを使う。
接続直後の情報照会で旧接続のtareが有効でも、現在の操作には使わない。最初の
stream開始の応答がchallengeと一致した時点で、hostは世代とtare epochを変えずに
`tare_valid=0`を期待する。品質記録もその時点の状態を記す。無荷重tareはこの開始後に
明示確認して行う。同じchallengeの再開で有効性を消したり、sampleに合わせて
期待世代・epoch・有効性を書き換えたりしない。
reset後はv3送信offとなり再handshakeが必要。hostはconnection epochとsequence逆行/停止も監視する。
v3送信中はvector送信を停止し、停止でv2へ戻る。sessionは永続identityではない。

### 送信周期と比較用build

Managed Firmware 1.1.0-preview.1候補の既定は最大80 Hz（12,500 μs）の送信試行で、
同じsourceから40 Hz（25,000 μs）と20 Hz（50,000 μs）の比較・退避用buildも作れる。
具体的な環境名・本体版は[Firmware README](../../firmware/loadcell_7ch/README.md)を参照する。
公開済みManaged 1.0.0は20 Hz、別のDraft PR #23は40 Hzの前段候補であり、
この変更が前段PRのmergeや公開を意味するわけではない。

選択はbuild時だけで行い、既存`stream3`にfieldやruntime切替commandを追加しない。
20/40 Hz buildは本体版にもsuffixを付け、同じsource SHAの80 Hz候補と区別する。
hostは版からADC変換速度や受信頻度を推測せず、実際のframeと品質を数える。
**80 frames/sは、7chの新しいADC変換80回/sや、全ch同時usable入力80回/sの保証ではない。**
ADC型番とRATE配線、実効fresh頻度・USB/CPU負荷は[実機受入](../operations/quality-stream-rate-acceptance.md)で確認する。

最後の試行からのunsigned経過時間で判定し、`micros()` rolloverをまたいでも早期送信しない。
長い処理の後はその時点の最新sampleを一度だけ試行し、過去の送信予定を一斉再生しない。
一度も計時を観測しないまま`micros()`が丸一周する時間は、この32-bit時計では識別できない。
出力backpressure中の試行はskipし、sequenceとfresh消費は完全なlineのenqueue成功時だけ進む。
256-byte queue内の既存lineは元のdevice時刻と値を保持し、drain時に新しい値・時刻で上書きしない。
queueが空いた次の周期にはその時点の最新rawを使い、中間sampleの履歴を蓄積しない。

センサfresh期限は従来通り50 ms。期限超過後の既存rawには`held|timeout`を付け、
新raw未取得ならraw/orientedは`?`とする。変換を取得せず前回rawを再送する場合はfreshにしない。
別の新規ADC変換で同じ数値を得た場合はfreshになり得るため、raw値の差分回数をADC変換回数と同一視しない。

## Sample

```text
sample3,<session>,<sequence>,<device_ms>,<tare_epoch>,<generation>,<tare_valid>,<raw0>.. <raw6>,<oriented0>.. <oriented6>,<flags0>.. <flags6>
```

実際のfield間に空白や `..` は含めず、合計28 fields。rawはwire CH順、
HX711の符号付き24-bit ADC（-8388608..8388607）、negation/tare/hold前。
欠測raw/orientedは`?`。orientedもwire順で、確認済み極性とsession tareを
`polarity * (raw-zero)` と一度だけ適用。hostのlogical permutationでは再反転しない。
全ch確認済み・tare有効でなければorientedは欠測。

flagsはbitmask: fresh=1, timeout=2, saturated=4, held=8, rejected=16。
signed 24-bit ADCの両endpoint `-8388608` / `8388607` はsaturated。
端点なのに saturated がない矛盾は Rust 受信側でも `InvalidFlags` として拒否する。
範囲内の大きな変化は fresh 単独でも起こり得る。値の差だけで配線不良や意図入力と断定しない。
fresh単独だけを校正/通常処理へ渡す。saturated/rejectedのrawは診断用に保持し、
前値保持をfreshと称さない。品質は取得状態であり計量学的な精度保証ではない。

tare開始は旧zeroを直ちに失効。全7chでfresh・非飽和sampleを各8件、開始後2000 ms以内に
収集し、各chのmax-minが2000 count以下なら平均をzeroとしてepochを更新する。
2000-count条件は手続的なsoftware gateであり、計量学的精度の保証ではない。
成功時のみ`ok3,<request>,tare,<changed_epoch>`を返す。失敗時tare_valid=0でerrorを返す。
EEPROMにzero/session/sequenceを書かない。settings変更でもtareを失効する。
hostは失敗・切断・設定/epoch変化で進行中captureと適用を失効させる。

error tokenは固定ASCII識別子（最大22 bytes）、response lineは最大41 bytes。
current error token群は`malformed_command`, `stale_session`, `stale_generation`,
`device_mismatch`, `settings_corrupt`, `busy`, `invalid_settings`,
`generation_exhausted`, `settings_write_failed`, `settings_verify_failed`,
`tare_epoch_exhausted`, `tare_quality`, `tare_timeout`, `tare_cancelled`。

取得/commandはbounded、センサready確認後も無期限waitしない。
-65536 impulseの原因や修復を証明した仕様ではない。

## preview.2の安全な情報照会alias

?3,<request> は既存の情報照会と同じframeを返し、stream・tare・EEPROMを変更しません。両凍結保管ソースが無視する文字だけを使います。通常の未知モニターは受信専用で、明示Info・setup・updateと既知IDの再照合ではaliasを使用します。GUIは無応答時にinfo / info3へ自動fallbackしません。preview.1はalias非対応なので、GUIの自動照会には対応Firmwareの初回導入が必要です。既存の明示CLIコマンドとv2/v3のwire frame形式は維持します。
