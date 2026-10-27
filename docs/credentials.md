# APIキーの接続

2026-10-23：`pmaf.credentials`で既存の秘密ファイル、またはVMのSecret Manager参照設定を読み込み、`HttpTransport`に渡す経路を追加した。

ローカルではGit管理外の`runtime/credentials.json`に、秘密ファイルの絶対パスだけを保存する。キーは既存ファイルで管理する。

```powershell
$env:PYTHONPATH='src'
python -m pmaf.credentials --config runtime/credentials.json
```

検査結果は会社ごとの設定状態だけを表示する。これはキーの読込・形式の検査であり、提供会社での認証結果は実接続試験で確認する。5社すべてが設定済みなら終了コード0、不足・不正があれば1を返す。

秘密ファイルは`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`GOOGLE_API_KEY`、`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`の代入、空行、コメントに対応する。引用符で囲んだ値も扱う。シェルとして実行せず、変数展開も行わない。

既存の接続部品から次のように利用する。

```python
from pmaf.credentials import from_config
from pmaf.providers.http import HttpTransport

transport = HttpTransport(key_source=from_config("runtime/credentials.json"))
# 有料通信は既定で無効。承認済みの接続試験でのみenable_paid_calls=Trueを指定する。
```

VM用設定は以下の形式で、`path`は版番号を固定した既存Secret Manager参照設定を指す。

```json
{"kind": "secret_manager", "path": "/etc/pmaf/secrets.json"}
```

VMでは割り当て済みサービスアカウントで取得する。[Google公式：Secret Managerの認証](https://docs.cloud.google.com/secret-manager/docs/authentication)。キーをリポジトリ・QB・成果物ZIPへコピーしない。

今回の接続範囲はキー取得からHTTP認証ヘッダーまで。定時実行は引き続き模擬経路を使用する。本番化にはモデルID・料金・契約リージョンに対応する接続先の確認、実料金予約、実接続試験、VMへの配置が必要。
