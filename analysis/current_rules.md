# 現行の運用方針

会話・X・Issueの資料を整理し、本人の判断や話の運びを根拠付きで分析する。原典は登録時の本文を保存し、索引、分類、本人補足、分析を別に管理する。最新件数は [進捗](../PROGRESS.md) を参照する。

| 段階 | 現在の運用 |
| --- | --- |
| 1 原典と索引 | 完了。出典・話者・本文を照合できる形で登録・保全 |
| 2 分類 | 会話3原本は完了。X・Issueの定期自動分類は2026-12-27に一旦終了（手動実行のみ） |
| 3 判断・口調 | 正式版 **v040**＋未統合資産をまとめた運用プロファイル（[consolidated_generation_profile.json](consolidated_generation_profile.json)）までで収集・分析を一旦完了 |
| 実運用（X話題→提示→修整蓄積→投稿） | [X高インプレッション話題フロー](../docs/X_TREND_WORKFLOW.md)へ移行。高インプレッション話題から `x-trend-agent` Issueを提示し、本人の確定文コメント＋Closeで手直し差分を蓄積＆自動投稿（API有効化前は履歴保存＋手動投稿リンク提示） |

X話題生成時は [生成プロンプト](../prompts/x_trend_post.md)、`analysis/v040/decision_policy.json`、`analysis/v040/publication_pairs.json`、[統合運用プロファイル](consolidated_generation_profile.json) を読む。旧RSS生成（[rss_value_slide.md](../prompts/rss_value_slide.md)）と第4段階の毎日検証ループは停止済み。短編は [専用手順](../stories/README.md) で制作する。

`x-trend-agent` Issueは、本人の確定本文をコメントしてクローズすると採用（修整差分を `data/publication_events.jsonl`・`data/x_trend_dispositions.jsonl`・`data/x_revision_diffs.jsonl` へ保存し、`X_AUTO_POST_ENABLED=true` 時は確定本文と完全一致するテキストをXへ自動投稿）、確定本文なしでクローズすると不採用（未投稿）。旧 `rss-agent` Issueは従来どおり手動コピー履歴のみを記録し、自動投稿しない。

運用文書の改訂前の写しは [保管庫](../archive/docs-before-2026-11-28/README.md) にある。
