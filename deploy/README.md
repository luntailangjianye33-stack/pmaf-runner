# 第6工程：Google Cloudへの配置

> 2026年10月29日追記：以下は第6工程の導入記録。現在の実装範囲はリポジトリ直下のREADMEを参照する。今回追加した基準予測の時刻付き記録と集計処理は、VMへまだ配置していない。32問のHOLD解除、実APIの定時実行、追加分野の結果判定と通し試験が本番配置の前提となる。

開発版0.7.0。Linuxへの導入スクリプト、systemdの設定、Secret Managerから鍵を取得する部品を用意した。スケジューラーは模擬API専用で、これらを導入しても実モデルへの送信は有効にならない。

2026年10月10日、Google CloudのUbuntu 24.04実機に導入し、146件のテスト、systemd、SSH切断、VM再起動を検査した。Secret Managerは試験専用値で実接続と照合を確認済み。本番API鍵の認証とモデル送信は未実施。結果はObsidianの「25_開発STEP6_クラウド実機検査」に記録した。

## 配置先

| 場所 | 内容 |
|---|---|
| `/opt/pmaf/0.7.0/venv/` | Linuxで新しく作るPython 3.12環境と配布用wheel |
| `/opt/pmaf/0.7.0/qa/` | テスト、試験QBの生成コード、配置設定 |
| `/var/lib/pmaf/experiment/` | 今回動かす試験。`qb`、`protocol`、台帳、回答、結果を含む |
| `/var/lib/pmaf/verification/` | 導入・通し試験の記録 |
| `/etc/pmaf/secrets.json` | 鍵の取得先と版番号。鍵の値は書かない |
| `/etc/systemd/system/pmaf.service` | OSが起動・停止・異常終了後の再起動を管理する設定 |

コードはroot、実験記録は専用ユーザー`pmaf`が所有する。サービス内ではQBと実験設定を読取り専用にする。SQLiteと回答原本はVMの永続ディスクに置き、Google Driveなどの同期フォルダーは使わない。外部バックアップとメール通知は第7工程で実装する。

## VMを用意するときの条件

- Ubuntu 24.04 LTS、x86_64、Python 3.12、systemdを対象とする。Windowsの仮想環境は転送しない。
- この版ではVMを作成するコマンドを自動実行しない。プロジェクト、課金、地域、VMの費用を決めた後に配置する。
- 実API鍵を読む段階では、専用サービスアカウントをVMへ割り当てる。必要な各Secretにだけ`roles/secretmanager.secretAccessor`を付与し、VMのOAuthスコープを`cloud-platform`にする。プロジェクト全体のOwner権限は不要。
- 秘密鍵JSONをダウンロードして配置しない。取得処理はGoogleの認証ライブラリからVMのサービスアカウントを使う。
- LLM・Eurostat・Secret Managerへの外向き通信が必要。本ソフトのための公開HTTPポートは不要。SSH権限は運用者に限定する。

## 導入

配布ZIPをVMに転送して展開する。日本語のファイル名を保持するため、Pythonの`zipfile`を使う。2026年10月10日のUbuntu実機では、`unzip`で展開した文書2件の名前が崩れ、ハッシュ照合が失敗した。Pythonで展開し直すと全件が一致した。以下はVM内で実行する。展開先は新しいフォルダーを指定する。

```sh
python3 -m zipfile -e PMAF_開発STEP6_0.7.0_20261008.zip pmaf-step6
cd pmaf-step6
```

同封した`SHA256SUMS`で転送後のファイルを照合し、成功してから導入する。

```sh
sha256sum -c SHA256SUMS
sudo apt-get update
sudo apt-get install -y python3.12-venv
sudo bash pmaf-runner/deploy/install_linux.sh "$PWD/wheels/pmaf_qb_prototype-0.7.0-py3-none-any.whl"
```

導入スクリプトはパッケージを固定した版でインストールし、サービスを登録する。自動起動の有効化や実験の開始はしない。既存の同版フォルダーやサービスがある場合は上書きせず停止する。途中で失敗した場合は表示された失敗箇所を確認し、作成済みのファイルを残したまま復旧方針を決める。

Linuxへの導入を記録する。

```sh
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python /opt/pmaf/0.7.0/qa/scripts/check_install.py --out /var/lib/pmaf/verification/install
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python /opt/pmaf/0.7.0/qa/scripts/check_step6.py --out /var/lib/pmaf/verification/process-smoke
```

後者は模擬APIを使って12回答を保存し、停止・再開後に重複しないことを検査する。Linuxでは実際にSIGTERMを送って正常終了を確認する。既存の出力先は使い回さない。この試験の成功だけではsystemdやクラウド上の稼働確認は完了しない。

## 時刻とsystemdの試験

Google Cloudの時刻同期設定を確認する。UTCで比較する設計と、OSの時計が正しいことは別々に確認する。

```sh
timedatectl status
chronyc sources
```

`chrony`がない環境では、実際に使われている時刻同期サービスを確認する。Googleは内部NTPサービスの使用を推奨している。同期が未完了、または異なるNTP方式が混在する場合は先に設定を確認する。同期状態と確認時刻を導入記録に残す。

新しい試験QBを作る。提示は実行から10分後なので、それまでに下記のサービス試験を開始する。間に合わなかった試験は遅れて送信されず、未実施として残る。記録を消してやり直さず、別の試験フォルダーを作ってサービスの参照先も合わせる。

```sh
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python /opt/pmaf/0.7.0/qa/scripts/prepare_deploy_smoke.py --out /var/lib/pmaf/experiment --lead-seconds 600
sudo systemd-analyze verify /etc/systemd/system/pmaf.service
sudo systemctl enable --now pmaf
sudo systemctl status pmaf --no-pager
```

SSHを切断し、提示時刻後に接続し直す。

```sh
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python -m pmaf.cli status --experiment /var/lib/pmaf/experiment
sudo journalctl -u pmaf --no-pager -n 80
```

`presentation.completed`が12であることを確認する。次に`sudo systemctl restart pmaf`を実行し、同じ回答が増えないことを確認する。VM再起動についても、試験記録を残して同じ確認を行う。この試験QBでは公表後の取得先を設定していないため、結果取得が保留になることは想定内である。

### 再起動前後の記録の照合（2026年10月9日追加）

`scripts/check_deploy_records.py`で、12回答の受付、試行数、台帳と原本の整合、QB・設定・回答ファイルのSHA-256を保存・比較する。スケジューラーと排他ロックを共有するため、必ずサービスを停止してから実行する。検査中は既存の復旧処理で台帳を原本と照合する。予測APIは呼ばない。保存先は実験フォルダーの外に置き、既存の検査記録は上書きしない。

このスクリプトは10月8日のZIPには含まれない。導入前は更新したリポジトリを使い、導入済みの場合は追加スクリプトを`/opt/pmaf/0.7.0/qa/scripts/`へ配置する。

12回答を受け取った後、基準を保存する。

```sh
sudo systemctl stop pmaf
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python /opt/pmaf/0.7.0/qa/scripts/check_deploy_records.py --experiment /var/lib/pmaf/experiment --out /var/lib/pmaf/verification/before-restart.json
sudo systemctl start pmaf
sudo systemctl restart pmaf
sudo systemctl status pmaf --no-pager
sudo systemctl stop pmaf
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python /opt/pmaf/0.7.0/qa/scripts/check_deploy_records.py --experiment /var/lib/pmaf/experiment --baseline /var/lib/pmaf/verification/before-restart.json --out /var/lib/pmaf/verification/after-restart.json
```

VM再起動の試験ではサービスを再度開始し、`systemctl is-enabled pmaf`を確認してからVMを再起動する。再接続後、`systemctl status pmaf`とjournalで自動起動・稼働を記録する。その後サービスを停止して、次を実行する。

```sh
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python /opt/pmaf/0.7.0/qa/scripts/check_deploy_records.py --experiment /var/lib/pmaf/experiment --baseline /var/lib/pmaf/verification/before-restart.json --require-new-boot --out /var/lib/pmaf/verification/after-vm-reboot.json
```

`--require-new-boot`はLinuxのboot IDが基準から変わったことも検査する。成功は保存記録の一致を示す。サービスの自動起動、SSH切断中の稼働、時刻同期、Secret Managerの接続は、それぞれ実機の記録で確認する。

```sh
sudo systemctl stop pmaf
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python -m pmaf.cli check --experiment /var/lib/pmaf/experiment
sudo systemctl disable pmaf
```

通常の停止には`systemctl stop`を使う。SIGTERMで新しい処理の受付を止め、開始済みの処理の終了を待つ。180秒を超えても終了しない場合はOSが強制終了する。その場合は送信結果が不明な依頼を再送せず、起動時に台帳と原本を照合する。

異常終了時の再起動は15秒後、5分間に最大3回。繰り返し失敗した場合は原因を直した後で`systemctl reset-failed pmaf`を使う。正常終了した処理は自動再起動しない。設定変更はサービス停止中に行う。既に計画を登録した実験の条件は変更せず、新しい実験として作成する。

## Secret Managerの接続確認

`secrets.example.json`を基に、利用するプロジェクトとSecret名、実際に登録された数値の版番号を指定して`/etc/pmaf/secrets.json`に保存する。所有者はroot、グループはpmaf、権限は0640とする。`latest`は受け付けない。モデル6枠のうち同じ提供会社を使う枠は、会社ごとの鍵を共有できる。

設定だけの検査は通信しない。

```sh
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python -m pmaf.secrets validate --config /etc/pmaf/secrets.json
```

実際の取得には明示的なフラグが必要。Secret Managerへのアクセスが発生するため、設定と権限を準備した後に実行する。予測APIは呼ばない。

```sh
sudo -u pmaf /opt/pmaf/0.7.0/venv/bin/python -m pmaf.secrets check --config /etc/pmaf/secrets.json --allow-secret-access
```

値はメモリ上で扱い、CRC32Cと形式を確認する。コンソールには成功・失敗と提供会社名だけを出す。鍵を環境変数、コマンド引数、台帳、ZIPへ書き出さない。現版では取得部品と接続確認コマンドまでで、実モデルの実行経路への接続は第3工程の残件である。

## 完了条件と残件

第6工程は、Linuxへの導入、SSH切断中の稼働、停止・再起動、VM再起動、Secret Managerの実接続まで確認して完了とする。2026年10月10日に試験用QB・模擬API・試験用Secretでこれらを確認した。本番開始条件は以下の残件を含む。

公表時刻の確認処理、実モデルIDと料金の確定、API送信、通知・バックアップ、72時間試運転は別に残る。クラウドの課金上限はこのプログラムの模擬費用台帳では制御できない。

## 仕様の根拠

2026年10月8日、Context7で`/websites/cloud_google_secret-manager`と`/systemd/systemd`を解決して問い合わせ、RESTの詳細は公式資料で補った。

- [Secret Managerの取得](https://docs.cloud.google.com/secret-manager/docs/access-secret-version)：VMの認証、CRC32C照合。コード例の秘密値の表示は採用していない。
- [Secret Manager REST API](https://docs.cloud.google.com/secret-manager/docs/reference/rest/v1/projects.secrets.versions/access)：版を指定したGET、応答の形式。
- [Secret単位のIAM](https://docs.cloud.google.com/secret-manager/docs/access-control)：必要なSecretだけに読み取り権限を付与する。
- [Google認証ライブラリ](https://google-auth.readthedocs.io/en/latest/reference/google.auth.transport.requests.html)：認証付きHTTP通信。gRPCのDLLに依存しない経路を使う。
- [systemd.service](https://github.com/systemd/systemd/blob/v255/man/systemd.service.xml)、[systemd.exec](https://github.com/systemd/systemd/blob/v255/man/systemd.exec.xml)：常駐、再起動、専用ユーザー、書込み範囲。
- [Google CloudのNTP](https://docs.cloud.google.com/compute/docs/instances/time-synchronization/configure-ntp)：内部時刻同期サービスの利用と外部NTPとの混在回避。
