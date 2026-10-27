# PMAF 欧州QB・実行準備コード 0.7.0

Python 3.12用。QB構築・検査、口座の読み込み、英語入力の組み立て、回答の保存、5社のAPI形式への変換、公式資料の結果判定と採点・集計、予定台帳による定時実行を実装しています。予測APIは模擬API専用です。0.7.0ではLinux導入・systemd・Secret Managerの取得部品と停止シグナルへの対応を追加しました。VMへの配置、実モデルとの接続、実料金の計算、本番の公表時刻確認、メール通知は残件です。

クラウドへの導入手順と検査範囲は[第6工程](deploy/README.md)を参照してください。導入スクリプトはサービスを開始せず、実API送信も有効化しません。

## 保存版を再検査する

このフォルダーでPython 3.12の仮想環境を作ります。固定した実行依存・ビルド依存を先に導入し、追加の依存解決とビルド時の別環境への自動導入を止めます。Windowsでは`.venv/bin/python`を`.venv/Scripts/python.exe`に読み替えます。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock -r build-requirements.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation .
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
```

開発中にコードの変更をすぐ反映する場合は最後の導入コマンドを`pip install --no-deps --no-build-isolation -e .`にします。OS・Python・導入したパッケージの版も実験記録へ残します。Linuxでの導入試験は未実施です。Windows用の仮想環境は配布しません。

## TODO 1を検査する

出力先は未作成のディレクトリを指定します。保存済み試作版を読み、新しいQBで構築検査・再構築・プレビューを行います。元の試作版は変更しません。

```sh
python scripts/check_step1.py --source ../experiments/pmaf_autumn_2026_prototype_20261006 --out ../step1-recheck
```

`summary.json`が検査結果です。コードの変更前後で問い・履歴・条件が変わっていないかも照合します。元のQBの`code_inventory.json`は旧版コードを指しているため、新版コードで旧版のコード照合まで合格させようとして書き換えないでください。旧版を完全に再検査するときは、保存済みの0.1.0 ZIPに含まれるコードを使います。

## 1口座の送信内容を見る

```sh
python -m pmaf.accounts --experiment ../experiments/pmaf_step1_20261006 --question-id "<qb/accounts/にある問いID>" --model-config-id openai-sol
```

出力の`payload`だけが将来のモデル入力です。`run_id`、ファイル照合値などは実験側の記録です。`question.md`全体は送らず、正本`account.json`の`question_en`、指定された2資料、個別規約、共通規約の英語部分、回答形式と予定時刻を取り出します。管理記録や過去公表の検査資料は含めません。

`protocol/runtime.json`でQBのmanifestとモデル設定の保存版を指定します。この照合値は正しい保存版を準備した段階で固定し、不一致が起きるたびに作り直さないでください。ハッシュの照合は第三者の時刻証明にはなりません。プレビューは実行禁止の口座でも可能ですが、`dispatch_allowed`は常にfalseです。

`config/models.template.json`は計画書の6枠を引き継いだ未確認のひな型です。候補IDは`candidate_api_model_id`に置き、実際に呼ぶ`api_model_id`、上限、接続確認は未確定としています。今回、提供状況の再調査やAPI接続はしていません。

模擬時刻によるスケジューラー試験は後の工程です。今回のプレビューは口座に保存された予定時刻をそのまま表示します。時間を短縮して動作試験を行うときも、元のQBを編集せず専用QBを作ります。

## 構造

- `src/pmaf/collect.py`：公開資料を原本と取得記録の組で保存。
- `src/pmaf/configuration.py`：JSONの読込、形式・時間条件の検査。旧`.yaml`は先頭コメント付きJSONとしてのみ対応。
- `src/pmaf/accounts.py`：保存版・参照範囲を検査し、指定項目から英語入力を作成。
- `src/pmaf/store.py`：回答原文、受付判定とSQLite台帳をQBの外へ保存。中断後の照合。
- `src/pmaf/build.py`：1対象につき点予測・二値確率予測の2口座を構築。
- `src/pmaf/validate.py`：スキーマ、系列、履歴、時間、比較値、尺度、参照、審査記録を検査。
- `src/pmaf/resolve.py`：公式公表表を取得・保存し、対象月・地域・単位・公表版を確認。結果はQB外で二形式が共用。
- `src/pmaf/score.py`：Brier score、二乗誤差、固定尺度による正規化二乗誤差を計算。
- `src/pmaf/analyze.py`：計画上の全run、得点、時刻差、工程別件数を出力。
- `src/pmaf/reproduce.py`：通信を禁止して再構築し、QBの全ファイルを照合。
- `schemas/account.schema.json`：0.1.0の口座スキーマ。予測・結果・得点の書き込みは禁止。
- `schemas/runtime.schema.json`、`models.schema.json`：今回のプレビュー用設定。
- `schemas/request.schema.json`：送信内容のプレビュー記録。
- `schemas/response.schema.json`、`submission.schema.json`：応答原本と受付判定。`outcome.schema.json`：公式結果と抽出根拠。

`schemas/`は`pmaf_schemas`としてインストールにも含めます。QBの中にあるスキーマを任意の判定規則として信用せず、コードと配布したスキーマで読み込みます。

収集処理は保存済み原本を上書きしません。原本と取得記録の一方だけが残った場合、再取得を止めます。通信エラーは`.error.json`に保存します。`.pending`や`.collect.lock`が残っている場合は中断時点を確認し、元ファイルを残して新しいスナップショット先でやり直します。正常稼働中のlockを削除して二重起動しないでください。

Git管理対象はコード、スキーマ、設定ひな型、小さな検査用入力、手順です。QBと実験記録は隣の`experiments/`に置き、鍵・仮想環境・回答・DBはコードリポジトリに含めません。

Git公開版のマニュアルを適用し、新しい混合形式のQBに合わせて検査コードを作成しました。過去の公開QBの検査件数を、そのまま今回の合格件数として転記していません。試作版の内容照合用manifestと、正式な凍結は別です。

## TODO 2：回答の保存を検査する

```sh
python scripts/check_step2.py --source ../experiments/pmaf_step1_20261006 --out ../experiments/step2_recheck
```

出力先は未作成のディレクトリを指定します。30口座に模擬記録を割り当て、受理6、無効12、通信結果不明6、未提出6になることを確認します。これは予測成績ではありません。API送信はなく、利用量は不明、費用は0として記録します。QBは保存版をコピーし、変更前後の全ファイルを照合します。構築時のコード一覧は0.2.0のまま残します。

```text
experiments/<実験ID>/
  qb/                              問い・資料・規約の保存版（変更しない）
  runtime/jobs.sqlite              実行と通信試行の台帳
  submissions/<run_id>/
    request.json                   問い・モデル設定・反復と送信予定内容
    attempts/0001/
      start.json                   通信試行を始める前の記録
      response.bin                 API応答全体に相当する原文バイト列
      answer.txt                   原文から抽出した回答文
      receipt.json                 受信時刻・利用量・費用・失敗理由・受付判定
    closure.json                   締切後に回答が未記録だった場合の記録
```

現段階は`Store(experiment, simulation=True)`で模擬記録のみ扱います。`register`、`start_attempt`、`finish_attempt`の順で保存し、`summary`で台帳を読みます。口座の予定時刻を使った試験であり、実際の送信時刻の取得、API原文からの回答抽出は次工程の接続処理で行います。`start.json`は送信完了の証明ではありません。

回答は`{"value": 数値}`だけを受け付けます。文字列、真偽値、重複キー、NaN・無限大、値域外を無効にします。受信が締切時刻ちょうどなら受理でき、締切後なら原文を保存して無効にします。実際の公表時刻が与えられた場合、公表と同時刻以降の回答も無効です。実公表時刻の取得・照合は後工程です。

原文・回答文・受付記録を保存してからSQLiteを更新します。再起動時は全ワーカーを停止した状態で`reconcile(workers_stopped=True)`を実行します。完全な受付記録があれば台帳に反映し、途中までしか保存されていなければ通信結果を不明として残します。原文の欠落・不一致は例外で停止します。未登録のファイルも消さず一覧に出します。`summary`は台帳の参照なので、中断やファイル異常の後には照合を済ませてください。

同じ内容の再保存は許し、異なる内容による上書きは止めます。受理済み・無効・通信結果不明の試行は再送できません。送信していないことが確認できた通信失敗だけ、明示的な`retry=True`で次の試行を登録できます。自動再送は実装していません。

未提出は0点や値0に変換せず、値をnullにします。未提出と記録した後に進行中の応答が届けば、期限後の無効回答として原文も残します。締切時点の未提出記録は消しません。得点はここでは計算しません。

0.3.1では、未提出の確認を繰り返しても最初の確認時刻を保持します。保存済みの未提出記録が欠落・変更されていれば停止し、台帳未反映の記録があれば先に照合を求めます。JSONの入れ子が深すぎて読めない応答も、原文を残して無効にします。受付スキーマ0.3.0とDBスキーマ版1は変更していません。

台帳の書き込みはSQLiteの短いトランザクションで直列化します。ネットワーク待ちはトランザクションに入れません。同じファイルシステムの一時ファイルと置換しないハードリンクを使うため、リンクを扱えるローカルディスク上で使用します。Windowsのローカルディスクで検査済み。クラウドのLinux環境とストレージ障害時の復元は配置・運用工程で確認します。

## TODO 3：API形式の応答を保存までつなぐ

```sh
python scripts/check_step3.py --source ../experiments/pmaf_step1_20261006 --out ../experiments/step3_recheck
```

新しい保存先で30口座×6モデル枠×1反復を模擬実行し、さらに7つのシナリオを第2反復へ割り当てます。これは機能検査用の割当であり、本番の反復数3回を変更するものではありません。APIへの送信は0回です。模擬のモデルIDは`mock-`で始まり、回答・利用量・時刻も模擬データです。保存済みの実モデル候補IDを確認済みとは扱いません。

1口座だけ試す場合も、新しい開発試験用の保存先を使用します。

```sh
python -m pmaf.run --experiment ../experiments/step3_recheck --question-id "<問いID>" --model-config-id openai-sol --repetition 3 --scenario normal
```

`--scenario`は`normal`、`invalid`、`not_sent`、`lost`、`partial`、`http_error`、`incomplete`を選べます。同じ実行を繰り返して別の回答に差し替えることはできません。

- `providers/protocol.py`：5社のAPIへの送信内容、応答本文・終了理由・利用量の解析。
- `providers/http.py`：実HTTPS接続用の部品。明示的に有効化しなければ送信しない。自動再試行・転送先追従・会話履歴の継続を行わない。
- `providers/mock.py`：各社の応答形式を使った模擬通信と時計。
- `run.py`：口座読込、開始記録、模擬通信、受付判定、保存を接続。

原文に加え、受付記録の`exchange`に認証情報を除く送信JSON、送信先、モデルID、HTTP状態、終了理由、応答モデル名を保存します。途中で切れた回答は、数値が読めても無効です。応答の一部だけを受信して切断された場合は、部分原文を残して通信結果不明とします。受付スキーマ0.4.0は従来の0.3.0の記録も読み込めます。DBスキーマ版1は変更していません。

実API用の部品はまだ実サービスで検査していません。試作QBの実行禁止と未確認のモデル設定を解除する操作は用意していません。実験用の送信経路へ接続する前に、モデルID・契約地域・対応パラメータ・料金を確認し、第5工程の費用予約と提示前確認を接続します。`HttpTransport`単体は予算管理や本番実行の許可を代替しません。

第5工程では模擬APIの経路に費用予約と提示前確認を接続しました。起動・停止・復旧と設定は[予定管理と実行](docs/scheduler.md)を参照してください。`python -m pmaf.cli --help`で操作を確認できます。

仕様の根拠、制限、利用量の数え方は[API接続の実装記録](docs/providers.md)を参照してください。

## TODO 4：公式資料から判定・採点・集計する

```sh
python scripts/check_step4.py --source ../experiments/pmaf_step1_20261006 --out ../experiments/step4_recheck
```

15対象×過去2回分の保存済み公式資料と、合計360件の模擬回答を使った機能検査です。元のQBを保持して検査専用QBを別に作ります。予測精度の実験ではありません。

```sh
python -m pmaf.resolve --experiment ../experiments/<実験ID> --release-target-id <対象ID> --source-url <公式公表ページURL> --attempt-id first
python -m pmaf.analyze --experiment ../experiments/<実験ID> --workers-stopped
```

結果は`outcomes/<release_target_id>/`、得点と集計は`analysis/`へ保存します。取得失敗・未解決・未提出も残し、欠測を0点にしません。公式ページに記載された公表時刻と、実際の公開を観測した時刻は区別します。後者は今回取得していないためnullです。集計前にワーカーを停止してください。詳細は[結果判定と採点](docs/outcomes.md)を参照してください。
