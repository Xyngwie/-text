# X高インプレッション話題の投稿案提示・手直し蓄積・自動投稿フロー

2026-12-27の本人の決定により、リポジトリでの定期的な収集・分析ワークフローを一旦終了し、第3段階までの分析資産（`v040`＋統合プロファイル `analysis/consolidated_generation_profile.json`）を用いた実運用フローへ移行しました。

## 全体の流れ

1. **高インプレッション話題の取得（`.github/workflows/x_trend_agent.yml`）**
   - `tools/x_trend_crawler.py` が公式 X API v2（日本トレンド `WOEID: 23424856` ＋直近検索 `public_metrics`）からインプレッション上位の話題を抽出します（懸賞・PR等のスパム除外、既存Issueとの重複排除あり）。
   - `config/x_crawler.json` で取得上限（既定：上位3トレンド×各10ポスト＝最大30ポスト読込、1日1件提示）を制限し、API従量コストを抑えます。
2. **投稿案の生成とIssue提示（`tools/generate_x_trend_issues.py`）**
   - `prompts/x_trend_post.md`、`analysis/v040/decision_policy.json`、`analysis/v040/publication_pairs.json`、`analysis/consolidated_generation_profile.json`（話の運び方5型・表記辞書・2025〜2026年X自然文体・AI臭さ抑制ルール）を参照し、URLなしのX向け短文初稿（60〜140文字目安）を `x-trend-agent` ラベル付きIssueとして作成します。
   - Issue本文には参考ポストURL・インプレッション数・未確認事項に加え、API未課金時でも使えるワンタップ手動投稿リンク（`x.com/intent/tweet`）を併記します。
3. **本人の手直しと承認（スマホから1操作）**
   - **採用・手直しして投稿**：確定文をコメント欄へ書き、**IssueをClose**します（初稿のまま使う場合も全文をコメントしてClose）。
   - **不採用**：コメントを書かずに**IssueをClose**します（不採用として記録され、投稿されません）。
4. **手直し蓄積と自動投稿（`.github/workflows/x_trend_feedback_and_post.yml`）**
   - `tools/x_trend_feedback.py` が本人アカウントによる操作と初稿ハッシュを検証し、以下を追記型台帳へ保存します。
     - `data/publication_events.jsonl`（初稿・本人修整・承認・実投稿のイベント履歴）
     - `data/x_trend_dispositions.jsonl`（Close時の採否履歴）
     - `data/x_revision_diffs.jsonl`（初稿と最終文の差分・類似度・投稿URLの蓄積）
   - `X_AUTO_POST_ENABLED=true` かつX投稿用キーが登録済みの場合、Close時に確定文と完全一致するテキストを `POST /2/tweets` で自動投稿し、投稿URLをIssueへ返信します。同一本文への二重投稿は台帳照合で防止します。

## 初期状態（安全側オフ）と有効化手順

X API課金の要否を後から決められるよう、初期状態では定期収集・自動投稿ともに安全側（オフ）になっています。

### 1. X話題の自動取得・提示を有効にする（読み取り）
- **GitHub Secrets**:
  - `X_BEARER_TOKEN`：X Developer Console の App Bearer Token（`GEMINI_API_KEY` は登録済み）
- **GitHub Variables**:
  - `X_TREND_AGENT_ENABLED` = `true`

※ 未設定のまま手動実行しても、認証未設定時はエラーにならず安全にスキップします。

### 2. Close時のX自動投稿を有効にする（書き込み）
- **GitHub Secrets**（OAuth 1.0a の4キー、または OAuth 2.0 User Access Token のいずれか）：
  - OAuth 1.0a（推奨・トークン期限切れなし）：`X_API_KEY`、`X_API_SECRET`、`X_ACCESS_TOKEN`、`X_ACCESS_TOKEN_SECRET`
  - または OAuth 2.0：`X_USER_ACCESS_TOKEN`
- **GitHub Variables**:
  - `X_AUTO_POST_ENABLED` = `true`

※ `X_AUTO_POST_ENABLED` が未設定／`false`、または投稿キー未登録のままIssueをCloseした場合は、**手直し履歴と差分だけを保存**し、Issueへ手動投稿リンクを返信します（手動投稿後に `投稿しました <投稿URL>` と返信すれば実投稿URLも台帳に紐づきます）。

## コスト目安（公式 X API v2 従量課金・2026年12月時点）

- 日本トレンド取得：\$0.01 / 回
- 投稿検索（既定：3トレンド×10件＝最大30ポスト）：\$0.005 × 最大30 ＝ 最大 \$0.15 / 回
- テキスト単独投稿（URLなし）：\$0.015 / 投稿（※URLを本文に含めると \$0.20 / 投稿）
- 既定設定（1日1回）の目安：月約 \$5 前後（X Developer Console 側での利用上限設定を推奨）

## 停止した旧ワークフロー（手動実行のみへ変更）

収集・分析フェーズの一旦終了に伴い、以下は定期実行（`schedule`）を停止しました（必要時のみ GitHub Actions の `Run workflow` から手動実行可能）。

- `.github/workflows/x_classification.yml`
- `.github/workflows/stage3_dialogue.yml`
- `.github/workflows/issue_analysis.yml`
- `.github/workflows/rss_ai_agent.yml`
- `.github/workflows/archive_issue_comments.yml`（毎時cronを停止し、Issue/コメント発生時の原典保全のみ継続）

既存の `rss-agent` ラベルIssueは従来どおり `.github/workflows/import_rss_feedback.yml` で手動コピー記録のみ扱い、CloseしてもXへ自動投稿されません。
