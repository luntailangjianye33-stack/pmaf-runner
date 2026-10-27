# 第8工程：本番候補の準備

0.8.1は候補版作成・検査の追加版。本番実行版ではない。scheduler、回答台帳、集計は依然として模擬実行専用で、実APIへの接続は未完了。

以下はリポジトリ直下で、Python 3.12の仮想環境を有効化し、固定依存を導入して実行する。Linuxでは `export PYTHONPATH=src:tests`、PowerShellでは `$env:PYTHONPATH='src;tests'` を設定する。

## 試験証跡

```sh
python scripts/check_step8.py --out ../step8-verification/matrix-new
```

模擬の提示→回答→判定→採点→CSV出力、未提出、誤形式、公表延期、資料取得失敗、予算停止、復旧時の再送防止などを検査する。結果とログ、通し試験の保存先を残す。提供会社ごとの通信形式も模擬応答で検査する。実モデル接続の証明にはならない。

```sh
python scripts/soak_step8.py --out ../step8-verification/soak-new --hours 72
```

これはオフライン試験を実時間で繰り返す補助検査。試験中のコード変更、試験失敗、子プロセスの15分超過を失敗として保存する。途中再開で経過時間を合算しない。中断後は新しい出力先でやり直す。72時間未満の成功を72時間完了にしない。強制終了ではRUNNINGのまま残る場合があり、成功と扱わない。

この補助検査だけでは、VM上のsystemd、本番スケジューラー、実API、通知を含む72時間連続試運転の要件を満たさない。定期検査の間隔は正常時300秒。実APIを呼ぶ設定はない。

## 本番用保存先の準備

```sh
python -m pmaf.release prepare --source ../experiments/pmaf_step1_20261006 --experiment ../experiments/pmaf_autumn_2026 --models config/models.template.json
python -m pmaf.release readiness --experiment ../experiments/pmaf_autumn_2026
python -m pmaf.release freeze --repo . --experiment ../experiments/pmaf_autumn_2026
python -m pmaf.release verify --repo . --experiment ../experiments/pmaf_autumn_2026
```

既存保存先は上書きしない。QBと必要な設定だけを引き継ぎ、回答・得点・実行台帳はコピーしない。モデルの計画上のIDを残し、接続確認済みのフラグは引き継がない。

`release_manifest.json`はコード、固定依存ファイル、設定、QBのSHA-256を記録する。現段階では `kind: candidate`、`formal_freeze: false`。ファイルの追加・削除・変更はverifyで検出する。`--production`による正式凍結は拒否する。本番実行の実装と受入証跡の検証機能が整うまで、本番版と表示しない。

## 公表予定の再確認

`pmaf.collect`で公式カレンダーと取得証跡を保存してから比較する。

```sh
python scripts/recheck_calendar.py --experiment ../experiments/pmaf_autumn_2026 --events ../step8-verification/official-calendar-20261011/calendars/events.json --out ../step8-verification/calendar-new.json
```

取得元、HTTP状態、ハッシュ、予定ID、終日指定、暫定予定、開始時刻、データセット、対象月を比較する。終日予定の開始時刻の差は、実際の公表延期が確定したことを意味しない。報告を保存するだけで、QBや送信許可を書き換えない。

## 正式凍結までの残件

計画書の6モデルについて実在・利用可否・料金・設定と認証を確認し、Secret Managerから実行処理へ接続する。実料金予約を含め、本番用の台帳・スケジューラー・集計を実装する。公式資料で正確な公表時刻を裏付け、必要ならQBを新版として構築する。障害メールの到達とVMでの72時間連続試運転を完了し、その証跡と最終コードを結び付けて正式凍結する。
