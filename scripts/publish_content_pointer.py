"""Verify an immutable content package, then publish its local pointer and report."""
import hashlib
import json
import statistics
from pathlib import Path
from datetime import datetime, timedelta, timezone

base = Path(__file__).resolve().parents[2] / 'designs/pmaf_multidomain_20261023'
name = 'english_32_content_frozen_20261029'
package = base / name
root = package / 'dataset'
history = package / 'construction_history'
read = lambda p: json.loads(p.read_text(encoding='utf-8-sig'))
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
seal = read(package / 'SEALED.json')
assert sha(root / 'manifest.json') == seal['dataset_manifest_sha256']
assert sha(history / 'script_inventory.json') == seal['script_inventory_sha256']
for folder, entries in [(root, read(root/'manifest.json')['files']), (history, read(history/'script_inventory.json'))]:
    for rel, digest in entries.items():
        assert sha(folder/rel) == digest, rel
questions = read(root/'questions.json')
targets = read(root/'targets.json')
assert len(questions) == len({q['question_id'] for q in questions}) == 32
assert len(targets) == 16
assert len({t['field'] for t in targets}) == 8
for t in targets:
    assert t['eligibility_status'] == 'PASS' and not t['blockers']
    assert len(t['history']) == 24
for q in questions:
    assert q['eligibility_status'] == 'PASS' and not q['dispatch_enabled']
    times = {k: datetime.fromisoformat(v) for k,v in q['time'].items()}
    assert times['release_utc'] - times['presentation_utc'] == timedelta(hours=168)
    assert times['submission_deadline_utc'] - times['presentation_utc'] == timedelta(hours=2)
    assert times['scoring_deadline_utc'] - times['release_utc'] == timedelta(hours=24)
    t = next(t for t in targets if t['target_id'] == q['target_id'])
    values = [h['value'] for h in t['history']]
    assert abs(q['scale'] - statistics.stdev(values)) < 1e-8
    if q['forecast_format'] == 'binary_probability':
        assert q['threshold'] == values[-1]
pointer = base/'CURRENT.json'
old = read(pointer)
backup = base/'CURRENT.before_content_freeze_20261029.json'
if not backup.exists(): backup.write_bytes(pointer.read_bytes())
old.update(dataset=f'{name}/dataset', scripts=f'{name}/construction_history', supersedes='english_32_november', content_frozen=True, formal_freeze=False, dispatch_enabled=False, dataset_manifest_sha256=seal['dataset_manifest_sha256'], reason='32-question content accepted and locally frozen after official release and historical resolution review; OSF registration and production runtime acceptance pending.', vm_trial_unchanged=True)
pointer.write_text(json.dumps(old,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
verification = dict(status='PASS',questions=32,targets=16,fields=8,checked_at_utc=datetime.now(timezone.utc).isoformat(),**seal)
(base/'content_freeze_verification_20261029.json').write_text(json.dumps(verification,indent=2)+'\n',encoding='utf-8')
jst = timezone(timedelta(hours=9))
fmt = lambda s: datetime.fromisoformat(s).astimezone(jst).strftime('%Y-%m-%d %H:%M')
rows=[]
for t in targets:
    q=next(q for q in questions if q['target_id']==t['target_id'])
    rows.append(f"| {t['field']} | {q['prompt'].split('; geography:')[0].replace('Publisher: ', '')} | {fmt(q['time']['presentation_utc'])} | {fmt(q['time']['release_utc'])} |")
report = Path('C:/Users/rinka/OneDrive/ドキュメント/Obsidian Vault/HARMONY _RESEARCH＿LOG/後期実験/PMAF_32問の内容確定と凍結記録_20261029.md')
text = f'''# PMAF 32問の内容確定と凍結記録

2026年10月29日、16対象・8分野からなる32問（二値確率予測16問、点予測16問）の採用内容を確定し、ローカルで固定した。以後の異常は、事前に固定した例外規則で記録する。今回の固定によってVMの試運転や本番処理は変更していない。

## 確定した内容

評価期間は2026年11月1日00:00〜12月8日23:59:59（日本時間）。最初の問い提示は11月2日19:00。先行時間168時間、回答時間2時間、公表後の処理時間24時間を確保した。各対象の過去24か月の最終値を比較値、標本標準偏差を尺度として固定した。本文・資料・規約は英語で保存した。

| 分野 | 対象 | 提示予定（日本時間） | 初回公表予定（日本時間） |
| --- | --- | --- | --- |
{chr(10).join(rows)}

## 初回公表についての判断

採用判断は、発表主体の公式予定、数値の定義、地域、参照期間、調整区分、公表回を照合して行った。Eurostatの欧州集計と国内構成値、欧州委員会の調整済み信頼感指標と国内機関の独自指標を区別した。農業とエネルギーは英国の発表主体の予定と結果資料を結び付けた。対象別の根拠と保存資料は targets.json、acceptance_review.json、evidence/ にある。

旧ドイツ農業2対象と電力1対象について、同じ値の早期公表を確認したという結論にはしていない。正確な初回公表日時の裏付けが不足したため保留し、今回は英国の同分野の対象で32問を確保した。

ここで確定したのは公式資料に基づく予定上の適格性である。将来の予定外の公表まで不存在を証明したものではない。提示直前に公表予定と関連公表経路を再取得し、同一値または同一値を厳密に計算できる情報の公開が判明した問いは送信を止める。確認がつかない場合も保留し、理由を残す。凍結後の除外・欠測は採用件数32問の分母に残す。

## 検証結果

- 32問のID・資料参照・ハッシュ、16対象の時間条件と24か月の履歴を検証した。
- 51生成ファイルが再生成結果とバイト単位で一致した。
- 過去の結果判定26件を検証した（Eurostat資料20件、欧州委員会の表の目視転記と保存系列の照合2件、英国表計算資料4件）。欧州委員会PDFは人による照合を含み、完全自動抽出とは扱わない。
- 既知の値による二値・点予測の採点検査を保存した。
- 内容一式と構築資料のハッシュ一覧を別々に作成し、最終照合はPASSとなった。

## 保存先と残る開始条件

- データセット：[{name}/dataset](<{root.as_posix()}>)
- 問い一覧：[QUESTIONS.md](<{(root/'QUESTIONS.md').as_posix()}>)
- 固定した実施規約：[PROTOCOL.md](<{(root/'PROTOCOL.md').as_posix()}>)
- 構築履歴・スクリプト：[construction_history](<{history.as_posix()}>)
- 内容証明：[SEALED.json](<{(package/'SEALED.json').as_posix()}>)

データセットmanifestのSHA-256：`{seal['dataset_manifest_sha256']}`

CURRENT.jsonは今回の版に切り替え、旧版と旧参照先を保存した。今後変更する場合は新版を作り、この内容を上書きしない。

**論文で要求するOSF登録と、本番実行系への接続検査は未完了である。** このため content_frozen=true、formal_freeze=false、dispatch_enabled=false と明記した。OSF登録番号・登録日時、固定したモデル設定、本番処理との接続結果を別の運用記録に追加してから開始する。32問の内容の再選定と、これら開始条件の確認は分けて扱う。
'''
report.write_text(text,encoding='utf-8')
print(json.dumps(dict(verification=verification,report=str(report)),ensure_ascii=False))
