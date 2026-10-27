# 第5工程：予定管理と実行

0.6.0では、問いごとの提示・締切・結果取得をSQLiteに登録し、時刻が来た処理を実行する。`start`は実時計を使う。予測APIは模擬APIに限定し、試作QBの実行禁止を維持する。

## 操作

```sh
python -m pmaf.cli init --experiment ../experiments/<実験ID>
# protocol/scheduler.json の取得先・試験条件を設定してから登録する。
python -m pmaf.cli plan --experiment ../experiments/<実験ID>
python -m pmaf.cli check --experiment ../experiments/<実験ID>
python -m pmaf.cli start --experiment ../experiments/<実験ID>
```

別の端末から状態を確認し、停止できる。

```sh
python -m pmaf.cli status --experiment ../experiments/<実験ID>
python -m pmaf.cli stop --experiment ../experiments/<実験ID>
```

停止指示は新しい依頼の開始を止め、開始済みの処理が終了してからプロセスを閉じる。再び`start`すると、保存した依頼・受付記録・台帳を照合して再開する。`check`は停止中に使う。状態確認と停止以外の操作には、同じ実験を二重に起動させないOSのファイルロックを使う。

```sh
# 仮のUTC時刻で1回だけ進める。試験用の実験フォルダーに限る。
python -m pmaf.cli start --experiment ../experiments/<試験ID> --once --at 2026-11-06T10:00:00Z
python -m pmaf.cli analyze --experiment ../experiments/<試験ID> --at 2026-11-14T10:00:00Z
```

`analyze`は停止中に全計画runのCSVを出力する。既存の`python -m pmaf.build`、`pmaf.run`、`pmaf.resolve`、`pmaf.analyze`も残してある。これらの直接操作を、同じ実験のスケジューラー稼働中に並行実行しない。プログラムからSchedulerを直接使う場合も、plan・recover・tickの間はRunnerLockを保持する。

## 予定と記録

- `presentation`：問い×モデル×反復ごとの提示。最初の送信は提示時刻から60秒以内を原則とする。値は実験設定に従う。
- `deadline`：回答締切の直後に受付記録を調べ、未提出を記録する。締切ちょうどに受け取った回答は既存の受付規則に従う。
- `outcome`：公表予定時刻以降に公式資料を取得・判定し、対応する回答を採点する。未解決の場合は、実験設定の追跡期限まで再取得する。
- `preflight`：提示前日の確認。各依頼の提示直前にも同じ確認を行う。

予定、状態の変更、費用予約は`runtime/jobs.sqlite`の追加テーブルに保存する。提示前確認の原本と理由は`runtime/preflight/`に保存する。回答は`submissions/`、結果は`outcomes/`、得点は`analysis/`に置く。固定したQBには追記しない。

予定はUTCで比較する。欧州の夏時間終了時には同じ現地時刻が2回現れるため、現地の文字列表現で期限を比較しない。タイムゾーンのない時刻も受け付けない。

## 提示前の確認

初期設定の`preflight.kind`は`unconfigured`で、送信を保留する。

`official`ではEurostatのカレンダーと統計APIを取得する。カレンダーの項目ID、対象月、データセット、公表予定時刻を照合し、同じ系列の対象月以降の値がAPIに存在する場合は保留する。取得に失敗した場合や、公表時刻を確定できない終日予定も保留する。これは指定した取得先での確認であり、他の場所での先行公表まで証明するものではない。

```json
{
  "kind": "official",
  "calendar_url": "https://ec.europa.eu/eurostat/o/calendars/eventsJson?…",
  "statistics_urls": {
    "<release_target_id>": "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/<dataset>?…"
  }
}
```

この断片を`scheduler.json`の`preflight`へ入れる。対象ごとに統計APIのURLを指定する。現在保存した試作カレンダーには終日予定があるため、本番の正式な時刻確認は残件である。

`fixture`は検査用JSONを参照する。`mode: simulation`、`calendar: unchanged`、`publication: not_found`を使い、ファイルのSHA-256も指定する。模擬確認を公式情報の確認として扱わない。

`target_sources`は対象IDごとに公表資料の`url`を指定する。過去資料による試験では`archive_path`と`provenance_path`を併記する。未指定の対象は結果取得を保留する。将来の公表ページURLの発見・確定は別途必要である。

## 再起動と費用

完了済みの回答は再送しない。開始記録だけが残った依頼や、応答を受信できたか不明な依頼は`uncertain`として残す。自動再試行するのは未送信が確認できた通信失敗のみで、追加2回を上限とする。不正形式の回答に再質問はしない。締切や最初の提示許容時間を過ぎた依頼も送信しない。

同時処理数は初期値4、上限32。依頼を送る前に、SQLiteの書込みトランザクションで費用を予約する。支出と予約の合計が上限を超える依頼は`budget_blocked`になる。自動で予算を増やしたり、対象を除外したりしない。通信結果が不明な予約は解放しない。

費用は円の100万分の1を整数で保存する。現在の金額は模擬試験用で、`reserve_per_request_micros`が1回の予約額、`mock_cost_micros`が試験上の支出額である。初期予約額は1円、模擬支出は0円。実料金表・トークン数・為替からの費用計算、およびクラウド請求の停止は未接続である。この台帳を実請求の上限保証として使用しない。

登録後に設定・モデル定義・QB manifest・試験資料を変更すると実行を拒否する。条件を変更する際は別の実験IDとフォルダーを作る。`runtime`と原本は一緒に保管する。DBだけを削除して再開しない。

## 検査と仕様の根拠

```sh
python -m unittest discover -s tests -v
python scripts/check_step5.py --out ../experiments/<未使用の試験名>
```

2番目は独立した試験QBを作り、約1分間の実時計試験で6つの模擬モデル×2問を実行する。停止・再起動後の重複とQBの変更を検査する。保存済みの研究用QBは変更しない。

Pythonの仕様はContext7で`/python/cpython`を解決した上で調べた。SQLiteの明示的なトランザクション、スレッドごとの接続、ZoneInfoの夏時間・foldを参照した。参照先は[sqlite3](https://docs.python.org/3.12/library/sqlite3.html)、[concurrent.futures](https://docs.python.org/3.12/library/concurrent.futures.html)、[zoneinfo](https://docs.python.org/3.12/library/zoneinfo.html)。実装の検査環境はWindows・Python 3.12で、Linux上の配置と長時間試運転は後続工程に残る。
