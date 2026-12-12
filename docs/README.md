---
status: canonical
owner: architecture
last_verified: 2026-12-12
canonical_for:
  - documentation source-of-truth map
related:
  - docs/contracts/documentation-contract.md
---

# Documentation Source of Truth Map

`Selfrionette-Device`のcurrent specificationは、このindexから辿れるcanonical documentを正とする。

## Decisions

| Topic | Canonical document | Meaning |
|---|---|---|
| MCU / firmware language | [ADR-0001](decisions/0001-retain-pro-micro-cpp-firmware.md) | Pro Micro継続、C++ firmware、AVR resource制約 |
| repository / integration boundary | [ADR-0002](decisions/0002-separate-device-management-from-simulation-plugin.md) | Device管理とXpotato-Sim Input Source Pluginの分離 |
| protocol v2 architecture | [ADR-0003](decisions/0003-versioned-ascii-protocol-v2.md) | 既存vector互換を保つversioned management protocol |
| stable device identity | [ADR-0004](decisions/0004-eeprom-provisioned-device-identity.md) | 128-bit IDのEEPROM provisioningとrole分離 |
| host core / CLI | [ADR-0005](decisions/0005-rust-host-core-cli.md) | Rust workspaceでpure coreとCLIを分離 |
| serial transport | [ADR-0006](decisions/0006-explicit-serial-transport.md) | explicit portだけをopenする独立transport layer |
| opt-in取得品質と個人runtime | [ADR-0011案](decisions/0011-opt-in-quality-stream-and-standalone-personal-runtime.md) | v2互換・装置補正と個人profileの分離 |
| bounded sample monitor | [ADR-0007](decisions/0007-bounded-identity-checked-monitor.md) | 期待identity確認後の有限diagnostic capture |

## Architecture

| Topic | Canonical document |
|---|---|
| repository ownership / directory boundary | [repository-boundaries.md](architecture/repository-boundaries.md) |
| Device Manager製品・操作体系（合成実装） | [device-manager-workflow.md](architecture/device-manager-workflow.md) |
| 必須の個体setup・個人校正と実装roadmap | [required-setup-calibration.md](architecture/required-setup-calibration.md) |

## Contracts

| Topic | Canonical document |
|---|---|
| documentation lifecycle / SoT rules | [documentation-contract.md](contracts/documentation-contract.md) |
| device / host / Xpotato-Sim boundary | [device-host-boundary.md](contracts/device-host-boundary.md) |
| 旧Sim 7ch producer（互換用） | [legacy-sim-serial-producer.md](contracts/legacy-sim-serial-producer.md) |
| firmware protocol v2 | [firmware-protocol-v2.md](contracts/firmware-protocol-v2.md) |
| opt-in品質付きprotocol 3 | [firmware-protocol-v3.md](contracts/firmware-protocol-v3.md) |
| stable device identity / provisioning | [device-identity.md](contracts/device-identity.md) |
| firmware memory budget | [firmware-memory-budget.md](contracts/firmware-memory-budget.md) |
| 旧Sim monitor / measure host処理 | [legacy-sim-host-tools.md](contracts/legacy-sim-host-tools.md) |
| 通常/開発者モード・native menu・USB候補 | [device-manager-session.md](contracts/device-manager-session.md) |
| GUIの実機列挙・受信確認 | [gui-live-monitor.md](contracts/gui-live-monitor.md) |
| 7軸の入力適合・オフライン比較 | [input-calibration.md](contracts/input-calibration.md) |
| host device core | [host-device-core.md](contracts/host-device-core.md) |
| serial transport | [serial-transport.md](contracts/serial-transport.md) |
| 品質付き入力の受信・速度・遅延・有界配信 | [quality-input-observability.md](contracts/quality-input-observability.md) |
| 正規化入力のローカルprocess bridge | [host-input-bridge.md](contracts/host-input-bridge.md) |
| Managerなしの正規化入力consumer | [normalized-input-consumer.md](operations/normalized-input-consumer.md) |
| 無荷重の7ch記録、脱力・意図入力・隣接指の診断（制御には不使用） | [intent-assay.md](operations/intent-assay.md) |
| identity-checked sample monitor | [sample-monitor.md](contracts/sample-monitor.md) |
| Firmwareの三系統・配布版・本体版・Protocol | [firmware-identification.md](contracts/firmware-identification.md) |
| 初回利用と研究室内共有 | [first-use-and-sharing.md](operations/first-use-and-sharing.md) |
| Device Manager firmware update and recovery | [firmware-update.md](contracts/firmware-update.md) |

## Operations

| Topic | Canonical document |
|---|---|
| Device Managerの検証層・再利用 | [device-manager-testing.md](operations/device-manager-testing.md) |
| GitHub配布・版選択の案内 | [device-manager-distribution.md](operations/device-manager-distribution.md) |
| Windowsバイナリの利用・生成 | [device-manager-distribution.md](operations/device-manager-distribution.md) |
| Git / PR workflow | [git-pr-workflow.md](operations/git-pr-workflow.md) |
| 実験用bridgeのbuild・serialなしの確認 | [bridge-build.md](operations/bridge-build.md) |
| 旧Sim firmwareの管理・build・採用順 | [legacy-sim-firmware.md](operations/legacy-sim-firmware.md) |
| 旧Sim monitor / measure操作 | [legacy-sim-host-tools.md](operations/legacy-sim-host-tools.md) |
| validation categories | [validation.md](operations/validation.md) |
| hardware / serial / flashing safety | [hardware-safety.md](operations/hardware-safety.md) |
| 品質付き20/40/80 Hzの比較・実機受入・退避 | [quality-stream-rate-acceptance.md](operations/quality-stream-rate-acceptance.md) |

公開済みの正式アプリは1.0.0です。本ソースにはManaged Firmware 1.1.0-preview.1の80 Hz候補を含み、物理的なfresh取得頻度は未確認です。公開済みの版・Assetsは[Release一覧](https://github.com/Xpotato1024/Selfrionette-Device/releases)を正とします。[配布手順](operations/device-manager-distribution.md)、[1.0.0 Release Notes](releases/device-manager-v1.0.0.md)、[Firmware候補の変更記録](releases/managed-firmware-v1.1.0-preview.1.md)に従って検証します。

## 必須setupと必須個人校正

- [ADR-0010案](decisions/0010-required-device-setup-and-personal-calibration.md)
- [workflow・domain/binding・実ストリーム/個人profile・consumer利用の正本](architecture/required-setup-calibration.md)

ソフトウェア実装・scripted transportによる検証と、実boardの接続/書込み/物理操作の受入を区別する。

## Planned canonical topics

まだ仕様を固定していない項目は、実装前に必要な範囲だけ追加する。

- dual-device role binding

未確定項目をこのindexだけで仕様化しない。


## ローカルレビュー中の校正GUI

- [calibration preview契約案](contracts/calibration-preview.md)
- [後続観測手順案](operations/calibration-observation.md)
- [ADR-0008案](decisions/0008-offline-device-manager-calibration.md)
- [GUI setup/start/stopと検証限界](../apps/device-manager/README.md)

実機のverified条件は未確定で、これらのdraftをphysical calibration成功契約として扱わない。

## 装置単独利用と保守

- [ADR-0009案: GUI常駐不要の装置設定](decisions/0009-standalone-device-configuration.md)
- [装置設定recordとjournal](contracts/device-persistent-settings.md)
- [Device Manager firmware update and recovery](contracts/firmware-update.md)

software-only試験は実機受入を意味しない。v2の値の意味・通信を維持し、新機能はopt-in protocol 3を必要とする。

## 入力適合のオフライン比較

- [記録JSONと実行手順](operations/input-calibration-replay.md)
- [合成記録generator](../examples/input-calibration/generate-synthetic.mjs)

実機の物理校正、GUIへの適用、装置の永続設定とは別段階。

## 初回の実機観測

- [30分必須・60分上限の試験計画とfield-test](operations/field-test-30-60min.md)
- [2026-10-16の実機観測（historical evidence）](reports/2026-10-16-field-observation.md)

品質unknownの観測記録と、校正用のusableデータを混同しません。

- [0.2.0-preview.1 実装・software検証と未達gate](reports/2026-10-16-device-app-completion.md)
