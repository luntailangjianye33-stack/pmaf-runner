# 実験を延期する

旧版を上書きせず、保存用のスナップショットと別の構築先を作る。
保存用の固定は、本番実行を認める正式凍結とは区別する。

```powershell
python -m pmaf.postpone --source ../experiments/pmaf_step1_20261006 --candidate ../experiments/pmaf_autumn_2026 --out ../postponement_20261020 --days 7
python -m pmaf.collect --requests ../postponement_20261020/collection_requests.json --inputs ../postponement_20261020/build/inputs
python -m pmaf.build --experiment ../postponement_20261020/build --out ../postponement_20261020/build/qb
python -m pmaf.validate --experiment ../postponement_20261020/build --qb ../postponement_20261020/build/qb --out ../postponement_20261020/validation.json
```

固定依存版を導入済みのPython 3.12を使う。取得失敗時は構築へ進まない。
カレンダーと統計履歴を再取得し、それ以外の資料は保存済みの出典と取得日時を引き継ぐ。
問いの公表予定は公式カレンダーから選び直す。公表日や参照月を一律に7日進めない。
取得時点で公表済みの対象や、時間条件から外れる対象は検査結果に残す。

`archive/snapshot_manifest.json`には旧版の全ファイルのSHA-256を保存する。
ハッシュは変更検知用で、第三者の時刻証明や書込み禁止ストレージを意味しない。
再実行は新しい出力先を指定する。取得処理のみ、同一URL・同一内容の保存済みファイルを再利用できる。
旧版の回答・台帳を新しい構築先へ引き継がない。

## VM側

1. コンソールでVMの状態と自動起動スケジュールを確認する。停止済みでも、外部の起動予約は別に確認する。
2. VM内の操作が必要なら起動・SSH接続し、`sudo bash postpone_hold.sh`を実行する。
3. 記録された`units-after.txt`、`state-after.txt`、`timers-after.txt`を確認する。
4. 新版は別フォルダーへ配置し、転送前後のSHA-256を照合する。既存の試験データを上書きしない。
5. 新版の正式凍結・通し試験までサービスを起動しない。記録回収後はVMを停止する。

このスクリプトは既知のPMAFサービスとタイマーを停止・自動起動無効化する。
Cloud Scheduler、Compute Engineのインスタンススケジュール、cron等が追加されていた場合は個別に確認する。
停止中のVMにスクリプトを用意しただけでは、実行済みと記録しない。
本番再開時は実験パスとQBハッシュを新版に合わせ、必要なサービスのみ明示的に有効化する。

Compute Engineの自動起動は[インスタンススケジュール](https://docs.cloud.google.com/sdk/gcloud/reference/compute/resource-policies/create/instance-schedule)として設定できる。VMの現在の停止状態と予約設定は別の確認項目となる。
