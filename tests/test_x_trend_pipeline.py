import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import generate_x_trend_issues as gen
import publication_feedback as pub
import x_api_client as xapi
import x_trend_crawler as crawler
import x_trend_feedback as fb


class XApiClientTest(unittest.TestCase):
    def test_oauth1_header_is_deterministic_with_fixed_nonce_and_timestamp(self):
        h1 = xapi.build_oauth1_header(
            "POST",
            "https://api.x.com/2/tweets",
            "ck",
            "cs",
            "at",
            "ats",
            nonce="fixednonce123",
            timestamp=1700000000,
        )
        h2 = xapi.build_oauth1_header(
            "POST",
            "https://api.x.com/2/tweets",
            "ck",
            "cs",
            "at",
            "ats",
            nonce="fixednonce123",
            timestamp=1700000000,
        )
        self.assertEqual(h1, h2)
        self.assertTrue(h1.startswith("OAuth "))
        for key in (
            "oauth_consumer_key",
            "oauth_nonce",
            "oauth_signature",
            "oauth_signature_method",
            "oauth_timestamp",
            "oauth_token",
            "oauth_version",
        ):
            self.assertIn(f'{key}="', h1)

    def test_has_posting_credentials_supports_oauth1_or_oauth2(self):
        self.assertFalse(xapi.has_posting_credentials({}))
        self.assertTrue(xapi.has_posting_credentials({"X_USER_ACCESS_TOKEN": "tok"}))
        self.assertTrue(
            xapi.has_posting_credentials(
                {
                    "X_API_KEY": "a",
                    "X_API_SECRET": "b",
                    "X_ACCESS_TOKEN": "c",
                    "X_ACCESS_TOKEN_SECRET": "d",
                }
            )
        )
        self.assertFalse(xapi.has_posting_credentials({"X_API_KEY": "a"}))

    def test_intent_url_encodes_japanese_text(self):
        url = xapi.intent_url("テスト投稿\n改行あり")
        self.assertTrue(url.startswith("https://x.com/intent/tweet?text="))
        self.assertIn("%0A", url)


class XTrendCrawlerTest(unittest.TestCase):
    def test_ranks_by_impressions_and_filters_spam_and_duplicates(self):
        config = json.loads((ROOT / "config/x_crawler.json").read_text(encoding="utf-8"))
        batches = [
            (
                "キャッシュレス手数料",
                {
                    "data": [
                        {
                            "id": "1001",
                            "author_id": "u1",
                            "created_at": "2026-12-27T01:00:00Z",
                            "text": "キャッシュレス手数料の引き下げ交渉について飲食店の負担が大きいという話が話題になっている。",
                            "public_metrics": {
                                "impression_count": 120000,
                                "like_count": 3000,
                                "retweet_count": 800,
                                "reply_count": 120,
                                "quote_count": 90,
                            },
                        },
                        {
                            "id": "1002",
                            "author_id": "u2",
                            "created_at": "2026-12-27T01:10:00Z",
                            "text": "フォロー&リポストでアマギフ抽選で当たるプレゼント企画！キャッシュレス手数料キャンペーン！",
                            "public_metrics": {"impression_count": 999999, "like_count": 9999},
                        },
                        {
                            "id": "1003",
                            "author_id": "u3",
                            "created_at": "2026-12-27T01:20:00Z",
                            "text": "手数料の仕組み自体を見直さないと小規模店舗は現金回帰するしかないという議論も出ている。",
                            "public_metrics": {"impression_count": 65000, "like_count": 1200},
                        },
                    ],
                    "includes": {
                        "users": [
                            {"id": "u1", "username": "alice", "name": "Alice"},
                            {"id": "u2", "username": "spam", "name": "Spam"},
                            {"id": "u3", "username": "bob", "name": "Bob"},
                        ]
                    },
                },
            )
        ]
        selected, inspected, met_floor = crawler.select_candidates(batches, config, max_items=1)
        self.assertTrue(met_floor)
        self.assertEqual(inspected, 2)  # spam excluded
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["source_tweet_id"], "1001")
        self.assertEqual(selected[0]["impressions"], 120000)
        self.assertEqual(len(selected[0]["related_posts"]), 1)

        # Deduplication skips already-issued tweet_id
        selected2, _, _ = crawler.select_candidates(batches, config, max_items=1, excluded_tweets={"1001"})
        self.assertEqual(selected2[0]["source_tweet_id"], "1003")


class XTrendIssueGenerationTest(unittest.TestCase):
    def test_issue_payload_roundtrips_with_feedback_parser(self):
        candidate = {
            "candidate_id": crawler.candidate_id_for("キャッシュレス手数料", "1001"),
            "trend_name": "キャッシュレス手数料",
            "source_tweet_id": "1001",
            "author_username": "alice",
            "impressions": 125000,
            "likes": 3000,
            "retweets": 800,
            "quotes": 90,
            "url": "https://x.com/alice/status/1001",
            "text": "飲食店のキャッシュレス手数料負担が話題。",
            "related_posts": [],
        }
        generation = gen.validate_generation(
            {
                "topic_summary": "飲食店のキャッシュレス決済手数料の負担をめぐる議論。",
                "facts": ["飲食店側から手数料負担の重さが指摘されている"],
                "uncertainties": ["具体的な料率改定案の詳細は一次資料未確認"],
                "discourse_move": "split_evaluations",
                "value_mapping": ["インフラ対価の妥当性と、力関係による条件固定を切り分ける"],
                "stance": "対価は認めつつも逃げ場のない条件固定は是正すべき",
                "draft": "決済インフラへの対価自体は当然必要だけど、逃げ場のない力関係で条件が固定されるのは別の話だよね。\n\n現場が耐えられる範囲に収まる仕組みへ直す動きは普通に歓迎したい。",
                "do_not_publish_reason": "",
            }
        )
        payload = gen.issue_payload(candidate, generation, intensity=1.95)
        self.assertIn("x-trend-agent", payload["labels"])
        self.assertIn("https://x.com/intent/tweet?text=", payload["body"])

        issue = {
            "number": 900,
            "state": "open",
            "created_at": "2026-12-27T02:00:00Z",
            "labels": [{"name": name} for name in payload["labels"]],
            "body": payload["body"],
        }
        meta = fb.parse_x_trend_issue(issue)
        self.assertEqual(meta["record_id"], candidate["candidate_id"])
        self.assertEqual(meta["draft"], generation["draft"])
        self.assertEqual(meta["intensity"], 1.95)
        self.assertEqual(meta["trend_name"], "キャッシュレス手数料")
        self.assertEqual(meta["source_tweet_id"], "1001")

    def test_consolidated_profile_loads_cleanly(self):
        profile = json.loads((ROOT / "analysis/consolidated_generation_profile.json").read_text(encoding="utf-8"))
        self.assertEqual(len(profile["discourse_moves"]), 5)
        self.assertIn("ww", profile["voice_dictionary_rules"]["avoid_exact_forms"])


class XTrendFeedbackAndPostTest(unittest.TestCase):
    def make_issue(self, draft="初稿テキストです。", state="open"):
        cid = crawler.candidate_id_for("話題テスト", "2001")
        candidate = {
            "candidate_id": cid,
            "trend_name": "話題テスト",
            "source_tweet_id": "2001",
            "impressions": 80000,
            "likes": 500,
            "retweets": 100,
            "quotes": 20,
            "url": "https://x.com/user/status/2001",
        }
        generation = {
            "topic_summary": "テスト要約",
            "facts": ["事実候補1"],
            "uncertainties": ["未確認1"],
            "discourse_move": "direct",
            "value_mapping": ["判断軸1"],
            "stance": "立場1",
            "draft": draft,
            "do_not_publish_reason": "",
        }
        payload = gen.issue_payload(candidate, generation, intensity=2.0)
        return {
            "number": 901,
            "state": state,
            "created_at": "2026-12-27T01:00:00Z",
            "closed_at": "2026-12-27T02:00:00Z" if state == "closed" else None,
            "labels": [{"name": name} for name in payload["labels"]],
            "body": payload["body"],
        }

    def test_close_without_comment_rejects_and_never_posts(self):
        issue = self.make_issue(state="closed")
        calls = []

        def fake_poster(text, env=None):
            calls.append(text)
            return {"id": "999", "text": text, "url": "https://x.com/i/web/status/999"}

        events, disp, diff, summary = fb.process_x_trend_feedback(
            [],
            issue,
            [],
            "Xyngwie",
            "Xyngwie",
            auto_post=True,
            env={"X_USER_ACCESS_TOKEN": "tok"},
            poster=fake_poster,
        )
        self.assertEqual(calls, [])
        self.assertEqual(events, [])
        self.assertEqual(disp["disposition"], "rejected")
        self.assertIsNone(diff)
        self.assertEqual(summary["post_status"], "rejected_no_final_text")

    def test_comment_while_open_records_revision_without_posting(self):
        issue = self.make_issue(draft="初稿です。", state="open")
        comments = [
            {
                "id": 10,
                "user": {"login": "Xyngwie"},
                "created_at": "2026-12-27T01:30:00Z",
                "body": "本人が直した最終案です。",
            }
        ]
        calls = []
        events, disp, diff, summary = fb.process_x_trend_feedback(
            [],
            issue,
            comments,
            "Xyngwie",
            "Xyngwie",
            auto_post=True,
            env={"X_USER_ACCESS_TOKEN": "tok"},
            poster=lambda t, env=None: calls.append(t) or {"id": "1", "text": t, "url": "https://x.com/i/web/status/1"},
        )
        self.assertEqual(calls, [])
        self.assertEqual([e["event_type"] for e in events], ["draft_created", "user_revised", "user_approved"])
        self.assertEqual(disp["disposition"], "pending")
        self.assertIsNone(diff)
        self.assertEqual(summary["post_status"], "not_closed")

    def test_close_with_revised_comment_posts_once_and_logs_diff_idempotently(self):
        issue = self.make_issue(draft="初稿です。かなり堅い言い方だ。", state="closed")
        comments = [
            {
                "id": 11,
                "user": {"login": "Xyngwie"},
                "created_at": "2026-12-27T01:30:00Z",
                "body": "初稿を手直しした自然な文面です。",
            },
            {
                "id": 12,
                "user": {"login": "github-actions[bot]"},
                "created_at": "2026-12-27T01:31:00Z",
                "body": "ボットの通知は無視されるべき",
            },
        ]
        calls = []

        def fake_poster(text, env=None):
            calls.append(text)
            return {"id": "777888", "text": text, "url": "https://x.com/i/web/status/777888"}

        events, disp, diff, summary = fb.process_x_trend_feedback(
            [],
            issue,
            comments,
            "Xyngwie",
            "Xyngwie",
            auto_post=True,
            env={"X_USER_ACCESS_TOKEN": "tok"},
            poster=fake_poster,
        )
        self.assertEqual(calls, ["初稿を手直しした自然な文面です。"])
        self.assertEqual(
            [e["event_type"] for e in events],
            ["draft_created", "user_revised", "user_approved", "published"],
        )
        self.assertEqual(disp["disposition"], "adopted")
        self.assertEqual(diff["origin"], "owner_revised")
        self.assertTrue(diff["posted"])
        self.assertEqual(diff["post_url"], "https://x.com/i/web/status/777888")
        self.assertEqual(summary["post_status"], "posted_via_x_api")
        self.assertTrue(summary["auto_posted_now"])

        # Re-running on same closed issue MUST NOT double-post
        events2, _, _, summary2 = fb.process_x_trend_feedback(
            events,
            issue,
            comments,
            "Xyngwie",
            "Xyngwie",
            auto_post=True,
            env={"X_USER_ACCESS_TOKEN": "tok"},
            poster=fake_poster,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(events2), len(events))
        self.assertEqual(summary2["post_status"], "already_published")
        self.assertFalse(summary2["auto_posted_now"])

        # Ledger validators pass
        pub.validate(events2)
        with tempfile.TemporaryDirectory() as tmp:
            dp = Path(tmp) / "disps.jsonl"
            fp = Path(tmp) / "diffs.jsonl"
            dp.write_text(json.dumps(disp, ensure_ascii=False) + "\n", encoding="utf-8")
            fp.write_text(json.dumps(diff, ensure_ascii=False) + "\n", encoding="utf-8")
            self.assertEqual(fb.validate_x_dispositions(dp), 1)
            self.assertEqual(fb.validate_revision_diffs(fp), 1)

    def test_close_with_auto_post_disabled_saves_diff_and_intent_link(self):
        issue = self.make_issue(draft="そのまま採用テスト", state="closed")
        comments = [
            {
                "id": 15,
                "user": {"login": "Xyngwie"},
                "created_at": "2026-12-27T01:40:00Z",
                "body": "そのまま採用テスト",
            }
        ]
        events, disp, diff, summary = fb.process_x_trend_feedback(
            [],
            issue,
            comments,
            "Xyngwie",
            "Xyngwie",
            auto_post=False,
            env={},
        )
        self.assertEqual([e["event_type"] for e in events], ["draft_created", "user_approved"])
        self.assertEqual(disp["disposition"], "adopted")
        self.assertEqual(diff["origin"], "copied_ai_draft")
        self.assertEqual(diff["similarity"], 1.0)
        self.assertFalse(diff["posted"])
        self.assertEqual(summary["post_status"], "saved_auto_post_disabled")
        self.assertTrue(summary["manual_intent_url"].startswith("https://x.com/intent/tweet?text="))

    def test_unauthorized_actor_is_rejected(self):
        issue = self.make_issue(state="closed")
        with self.assertRaises(SystemExit):
            fb.process_x_trend_feedback([], issue, [], "Xyngwie", "someone-else")


if __name__ == "__main__":
    unittest.main()
