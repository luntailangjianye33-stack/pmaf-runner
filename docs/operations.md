# PMAFの運用操作（第7工程、0.8.0）

普段使うのは「起動」「状態を見る」「停止」の三つ。初回の配置と障害試験は後半を参照する。この版も予測は模擬API専用。

## 起動する

1. Google Cloudで対象VMを起動し、SSH接続する。
2. 試験用の設定と監視先が正しいことを確認して、次を実行する。

```sh
sudo systemctl start pmaf-step7
sudo systemctl start pmaf-operations.timer
sudo systemctl status pmaf-step7 pmaf-operations.timer --no-pager
```

Cloud Monitoringで初回の`heartbeat`と`unhealthy=0`の受信を確認してから、対象のアラートポリシーを有効にする。有効化後にも稼働信号を受信したことを確認する。データを一度も受信していない監視は、信号途絶を検知できない。

## 状態を見る

```sh
sudo systemctl status pmaf-step7 pmaf-operations.timer --no-pager
sudo cat /var/lib/pmaf/operations-step7/last-health.json
sudo journalctl -u pmaf-step7 -u pmaf-operations --no-pager -n 60
```

`last-health.json`の`issues`が空なら、直近の監視処理で異常を見つけていない。ファイルの時刻も見る。VMが停止した場合や監視処理自体が止まった場合は、Cloud Monitoring側の信号途絶で検知する。

## 計画的に停止する

1. Cloud Monitoringの対象アラートポリシーを無効にする。
2. サービスを止める。

```sh
sudo systemctl stop pmaf-step7 pmaf-operations.timer
sudo systemctl stop pmaf-operations.service
```

必要なら停止後に最終バックアップを作り、`cycle`を1回実行して保存する。作業後はVMを停止する。データ回収前にVM・ディスク・バケットを削除しない。

## バックアップと復元の仕組み

PMAFの処理が一区切りつき、並列処理がすべて終了した時点で、SQLiteのbackup APIで台帳を複製する。同じ排他ロックの下でQB・設定・回答原文・結果をZIPへ保存する。実行中のSQLiteファイルをそのままコピーしない。稼働中は約1時間ごと、停止中は次の手動コマンドで作れる。

```sh
sudo -u pmaf /opt/pmaf/0.8.0/venv/bin/python -m pmaf.operations backup --experiment /var/lib/pmaf/experiment-step7 --destination /var/lib/pmaf/backups-step7
sudo -u pmaf /opt/pmaf/0.8.0/venv/bin/python -m pmaf.operations cycle --config /etc/pmaf/operations.json --allow-cloud
```

約1分ごとのsystemdタイマーが未送信ZIPをCloud Storageへ送る。既存オブジェクトを上書きできない条件を付け、送信結果が不明な場合も同じオブジェクト名で照合する。CRC32Cとサイズの一致を確認し、オブジェクト世代番号とSHA-256を`operations-step7/uploaded/`へ保存する。この経路は予測APIを呼ばない。

クラウドから復元する場合は、送信記録を使って世代を指定して取得する。

```sh
sudo -u pmaf /opt/pmaf/0.8.0/venv/bin/python -m pmaf.operations download --record /path/to/upload-record.json --destination /var/lib/pmaf/recovered.zip --allow-cloud
sudo -u pmaf /opt/pmaf/0.8.0/venv/bin/python -m pmaf.operations restore --archive /var/lib/pmaf/recovered.zip --sha256 RECORDED_SHA256 --destination /var/lib/pmaf/restore-test-new
```

復元先は存在しないフォルダーを指定する。ZIP全体と各ファイルのハッシュ、SQLite、台帳と回答原本を検査し、成功した場合だけ復元先を確定する。復元しても予測は開始せず、台帳の停止フラグを立てる。元の実験と復元先を同時に起動しない。

現版は展開後500 MiB以下の実験を対象とする。上限を超える場合は失敗として残る。バックアップ中は次の処理開始が待たされるため、第8工程で所要時間と締切への影響を測る。自動削除は行わず、使用容量を監視して記録回収後に保存期間を決める。APIキーは実験フォルダーへ置かない。

## 通知する異常

| 状況 | 検知方法 |
|---|---|
| 処理失敗・無効回答・結果不明 | 台帳のerror／failed／invalid／uncertain |
| 提示漏れ | 提示期限を過ぎても未完了 |
| その他の工程の期限超過 | expired状態 |
| PMAF停止・長時間停止 | 処理後の稼働記録が10分以上更新されない |
| バックアップ失敗・遅延 | 送信失敗、または2時間以上新しいバックアップがない |
| VM停止・監視停止・外向き通信断 | Cloud Monitoringへの信号が5分間途絶える |

停止VMのメトリクス除外を避けるため、監視リソースには`global`、識別子には固定の`monitor_id`を使う。通知はインシデント開始時だけに設定し、正常時メールと回復メールは送らない。異常が継続している間は同じインシデントとして扱う。検知時間に加えてクラウド側の評価・配送遅延がある。

通知が来たら、まずVMとサービス状態を確認し、`last-health.json`の理由とjournalを見る。結果不明の予測は再送せず、原文と台帳を照合する。復旧後の監視値が正常へ戻ったことを確認する。メールの到達確認は、インシデント作成の確認とは別に記録する。

## 初回配置と検査

1. 専用の非公開Cloud Storageバケットを同一リージョンに用意する。Uniform bucket-level accessとPublic access preventionを有効にする。
2. VMのサービスアカウントへ、そのバケットだけのObject CreatorとObject Viewer、プロジェクトのMonitoring Metric Writerを付与する。削除・上書き・監視設定変更の権限は付けない。
3. `install_step7.sh`で0.8.0を別ディレクトリへ導入する。0.7.0と第6工程の記録は保持する。
4. `operations.example.json`を実環境に合わせ、root:pmaf・0640で`/etc/pmaf/operations.json`へ保存する。
5. 新しい`experiment-step7`を準備し、模擬回答を保存する。
6. アップロード、世代指定ダウンロード、別フォルダーへの復元を実行して照合する。
7. `prepare_alert_policies.py`で無効状態のポリシーJSONを生成する。Cloud Monitoringへ登録し、初回受信を確認してから有効化する。
8. 試験専用の実験で処理失敗・提示漏れ・プロセス停止・VM停止を順に起こし、各メールの到達を確認する。途中で正常状態へ戻してから次の試験へ進む。
9. 検査記録を回収し、試験用ポリシー・サービス・タイマーを停止する。

現時点の実測結果はObsidianの第7工程報告を参照する。この手順やコードが存在することだけでは、クラウド接続・メール到達の完了とはしない。

仕様根拠：Context7のCloud Monitoring・Cloud Storage・Cloud SDK資料、[信号途絶アラート](https://docs.cloud.google.com/monitoring/alerts/metric-absence)、[通知開始条件](https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.alertPolicies)、[Storageの世代条件付き作成](https://docs.cloud.google.com/storage/docs/json_api/v1/objects/insert)。
