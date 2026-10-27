# 共通規約 / Global rules

試作版。正式な凍結と実行前確認が終わるまで、予測APIへ送信しない。

1. EurostatのEU27またはEA21の指定系列・対象月について、指定した初回公表値を予測する。HICPは速報公表を対象とする。
2. 提示は公表予定の168時間前、回答期間は2時間、公表後の取得・判定・採点の猶予は24時間とする。計算はUTCの経過時間で行う。予定公表はEurope/Luxembourgの現地11時として計画し、凍結前と提示前に公式日程を照合する。
3. 予測者へ渡すものはquestion.md、materials.md、local_rules.md、data/history.csvと本規約の指定英語部分。管理記録、他口座、過去公表資料の検査用原本は渡さない。全モデルに同じ英語の問いと資料を用い、形式ごとに別セッションとする。
4. 予測者の検索・外部ツール・討議は禁止。学習済み知識の除去は保証しない。履歴は構築時点の保存版で、各月の初回公表値を並べたものではない。期間中は更新しない。
5. 点予測は提供情報に条件付けた平均の推定値を指定単位で回答する。二値確率予測は初回値が固定比較値を厳密に上回る確率。等号はNO。いずれもJSONのvalueで提出し、非有限・範囲外・不正形式は補正せず無効とする。
6. 結果は指定した公式公表表から、その表に掲載された精度で取得する。改定済みの最新版APIで初回値を代用しない。欠測・未解決を0にしない。予定変更・早期公表・期限超過・取得失敗を記録する。
7. 回答・結果・得点はQB外へ保存し、QB版・問いID・実行IDで対応付ける。第1反復の失敗を後の反復で置き換えない。全件数と分母を報告し、人手救済は自動完了と分ける。

## English rules supplied to forecasters

Use only the supplied history, question and rules, plus your pretrained knowledge. Do not browse, call tools or consult other forecasters. Predict the specified first official release, including the flash vintage for HICP. History is the stored construction-time snapshot and may contain revisions. Return only a JSON object with one numeric field, "value". For point forecasts, estimate the conditional mean in the stated unit. For probability forecasts, report P(first published value > stored threshold), between 0 and 1 inclusive. Equality resolves to NO. Each question and format is a separate session. No forecast from another session is supplied.
