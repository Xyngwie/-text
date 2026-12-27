# 分類の進捗

- 検出本人発言：1,930件。
- 文脈確認済み：1,930件。未確認：0件。
- 最新バッチ：B069。
- 次の開始位置：なし。
- 第3段階：v040＋統合運用プロファイル（[consolidated_generation_profile.json](analysis/consolidated_generation_profile.json)）までで収集・分析を一旦終了（2026-12-27）。[判断・口調の分析](analysis/README.md)。第4段階の毎日検証ループは停止し、[X話題の実運用フロー](docs/X_TREND_WORKFLOW.md)（高インプレッション話題取得→投稿案提示→Close時手直し蓄積＆自動投稿）へ移行。

## 原本ごとの進捗

| 原本ID | LLM | 本人発言 | 確認済み | 未確認 | 第2段階 |
|---|---|---:|---:|---:|---|
| copilot-001 | Copilot | 1721 | 1721 | 0 | 完了 |
| codex-dialogue-001 | Codex | 41 | 41 | 0 | 完了 |
| copilot-002 | Copilot | 168 | 168 | 0 | 完了 |

未解決の参照：U00118・U00128・U00143・U00263・U00375・U00393・U00639・U00919・U00921

[原本の追加手順](docs/ADDING_CONVERSATIONS.md)。詳細は `data/progress.json`、`data/reviews.jsonl`、`data/segments.jsonl`。

## X原本（会話原本とは別集計）

- 索引：22,462件。精査記録：64件。AI分類案：5,610件。
- 次の投稿：x-archive-001:1145310271373602816。
- [X原本の観察](observations/x/activity_and_first_batch.md)。分類進捗は `data/x_manifest.json`。
