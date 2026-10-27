# API接続の実装記録

2026年10月7日。ソフトウェア0.4.0。

## 実装範囲

OpenAIの2枠とAnthropic、Google、DeepSeek、Alibaba Cloudの各1枠に対応する。ここでの「対応」は、送信JSONと応答解析のコードを用意したという意味である。候補モデルへのアクセス権、モデルID、サンプリングパラメータの対応は、実接続でまだ確認していない。

`run.py`では試作QBの実行禁止を維持し、模擬APIを使う。`HttpTransport`は実HTTPS接続の部品であり、呼出側が明示的に有効化し、鍵を渡した場合だけ通信する。今回この経路から外部サービスを呼んでいない。認証ヘッダー、鍵、例外に含まれる可能性のある秘密は記録へ転記しない。

設計書ではSDKを包む案としていたが、今回の範囲は非ストリーミングのテキスト応答1件に限定した。HTTP本文をそのまま保存し、自動再送を避けるため、Python標準ライブラリの`http.client`から公式REST APIを呼ぶ実装にした。追加のSDK依存はない。モデル固有の機能を広げる場合は、SDK採用を再検討する。

## 参照した一次資料

| 提供元 | 送信・取得の対応 | 一次資料 |
|---|---|---|
| OpenAI | Responses API。`input`、`max_output_tokens`。`output`内の回答テキストを取得し、`status`を確認 | [Create a model response](https://developers.openai.com/api/reference/python/resources/responses/methods/create) |
| Anthropic | Messages API。`system`と`messages`を分離し、`max_tokens`を指定。テキストと`stop_reason`を取得 | [Create a Message](https://platform.claude.com/docs/en/api/messages/create) |
| Google | `generateContent`。`systemInstruction`、`contents`、`generationConfig`。候補1件の回答と`finishReason`を取得 | [Generating content](https://ai.google.dev/api/generate-content) |
| DeepSeek | Chat Completions。`messages`と`max_tokens`。`choices`の回答文と`finish_reason`を取得 | [Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/) |
| Alibaba Cloud | OpenAI互換のChat Completions。国際向け共有エンドポイントを仮の接続先とする | [互換API](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope)、[公式SDKの地域・接続先説明](https://github.com/dashscope/dashscope-sdk-python#region-and-endpoint-configuration) |

DeepSeekの仕様ページはWeb取得で失敗したため、同じ公式URLをHTTP GETで取得し、本文を確認した。HTTP 200、142,966 bytes。実験APIへの接続ではない。Alibabaの契約地域・ワークスペースにより接続先が変わるため、現在の固定接続先を契約後に確認する。

## 回答の取り出し方

各社のJSONから、回答として返されたテキストだけを取り出す。OpenAIのreasoning、Anthropicのthinking、Googleのthought、互換APIのreasoning_contentは予測値として扱わない。コードブロックの除去やJSONの修復、妥当な回答が得られるまでの再質問は行わない。

HTTPエラー、拒否、出力上限での打切り、回答の欠落は原文を保持し、無効として記録する。通信の成否が不明なときは`uncertain`とする。途中まで受信した本文があれば、その部分も保存する。今回のHTTPクライアントは通信エラーを「未送信」と断定せず、自動再送しない。模擬APIでは、送信前に失敗したケースも別に試す。

## 時刻・利用量・費用

模擬実行では専用時計を使用する。開始前に試行を台帳へ登録し、応答後に受信時刻を記録する。通信待ち中はDBの書き込みトランザクションを保持しない。実API接続を本番経路につなぐ際には、実時計による取得を接続する。

利用量は各社の返す値から記録する。OpenAIはinput/output、互換APIはprompt/completionを対応付ける。Anthropicの入力は通常入力とキャッシュ作成・読込を合計する。Googleの出力は候補の出力とthoughtsを合計する。これは利用トークン数の整理であり、各社の課金単価が同じという意味ではない。詳細は応答原文に残る。値が取得できなければnullとし、0とはみなさない。

模擬実行の費用0円・入力100トークン・出力10トークンはテスト用の値である。実APIの円換算は未実装。料金表、キャッシュ等の課金区分、為替、費用予約を本番経路に接続するまでは、自動実験を有効化しない。

## 実装上の制限

1回の非ストリーミング応答だけを扱う。検索、ツール呼出し、バッチ、会話IDによる継続は使わない。送信本文は512 KiBまで、応答は2 MiBを上限として読込を止める。HTTP接続の転送先には追従しない。TLS検証は標準ライブラリの既定値を使用する。外部サービスとのTLS接続試験は未実施である。

模擬実行では出力上限256トークン、待機上限120秒を使用する。どちらも本番設定の決定ではない。本番の推論・出力上限はモデルごとに確認する。現在は温度、top-p、一部のseedだけを受け付け、未対応のパラメータやモデル・上限・ツールの上書きを拒否する。

単体試験では応答形式、秘密を含む例外の抑制、自動再送の不在、本文の欠落・過大応答を確認する。HTTP本文の途中切断はPythonのHTTPパーサーでも試す。こうした試験と、契約済みモデルから実際に回答を得る接続試験は区別する。
