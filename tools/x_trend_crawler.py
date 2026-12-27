#!/usr/bin/env python3
"""Crawl high-impression Japanese X topics via official X API v2 for owner review."""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from x_api_client import XAPIError, fetch_trends, search_recent_posts

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/x_crawler.json"
CANDIDATE_ID_RE = re.compile(r"<!-- candidate-id:(xtrend-[0-9a-f]{20}) -->")
TWEET_ID_RE = re.compile(r"<!-- source-tweet-id:(\d+) -->")


def candidate_id_for(trend_name, tweet_id):
    raw = f"xtrend|{trend_name.strip().lower()}|{str(tweet_id).strip()}"
    return "xtrend-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def normalize_text(post):
    note = post.get("note_tweet") or {}
    text = note.get("text") or post.get("text") or ""
    return text.strip()


def contains_excluded(text, exclude_keywords):
    lowered = text.casefold()
    return any(term.casefold() in lowered for term in exclude_keywords)


def build_search_query(topic, language="ja"):
    cleaned = topic.strip().replace('"', " ")
    if not cleaned:
        raise ValueError("Empty topic query")
    quoted = f'"{cleaned}"' if " " in cleaned else cleaned
    return f"{quoted} lang:{language} -is:retweet -is:reply"


def load_existing_issue_markers(repo):
    result = subprocess.run(
        [
            "gh",
            "issue",
            "list",
            "--repo",
            repo,
            "--label",
            "x-trend-agent",
            "--state",
            "all",
            "--json",
            "body",
            "--limit",
            "200",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return set(), set()
    candidates = set()
    tweet_ids = set()
    for item in json.loads(result.stdout or "[]"):
        body = item.get("body") or ""
        m = CANDIDATE_ID_RE.search(body)
        if m:
            candidates.add(m.group(1))
        t = TWEET_ID_RE.search(body)
        if t:
            tweet_ids.add(t.group(1))
    return candidates, tweet_ids


def rank_posts_for_topic(topic, search_response, config, excluded_candidates=None, excluded_tweets=None):
    excluded_candidates = excluded_candidates or set()
    excluded_tweets = excluded_tweets or set()
    exclude_keywords = config.get("exclude_keywords", [])
    min_text_length = int(config.get("min_text_length", 25))
    users = {
        u["id"]: u
        for u in (search_response.get("includes") or {}).get("users", [])
        if "id" in u
    }
    ranked = []
    for post in search_response.get("data", []):
        tweet_id = str(post.get("id") or "").strip()
        if not tweet_id or tweet_id in excluded_tweets:
            continue
        cid = candidate_id_for(topic, tweet_id)
        if cid in excluded_candidates:
            continue
        text = normalize_text(post)
        if len(text) < min_text_length or contains_excluded(text, exclude_keywords):
            continue
        metrics = post.get("public_metrics") or {}
        impressions = int(metrics.get("impression_count") or 0)
        likes = int(metrics.get("like_count") or 0)
        retweets = int(metrics.get("retweet_count") or 0)
        replies = int(metrics.get("reply_count") or 0)
        quotes = int(metrics.get("quote_count") or 0)
        engagement = likes + retweets * 2 + quotes * 2 + replies
        author = users.get(post.get("author_id"), {})
        username = author.get("username") or "i"
        ranked.append(
            {
                "candidate_id": cid,
                "trend_name": topic,
                "source_tweet_id": tweet_id,
                "author_username": username,
                "author_name": author.get("name") or "",
                "created_at": post.get("created_at") or "",
                "text": text,
                "url": f"https://x.com/{username}/status/{tweet_id}",
                "impressions": impressions,
                "likes": likes,
                "retweets": retweets,
                "replies": replies,
                "quotes": quotes,
                "engagement_score": engagement,
                "source_claim_status": "x_post_not_independently_verified",
            }
        )
    ranked.sort(key=lambda item: (item["impressions"], item["engagement_score"]), reverse=True)
    return ranked


def select_candidates(topic_batches, config, max_items, excluded_candidates=None, excluded_tweets=None):
    min_impressions = int(config.get("min_impressions", 50000))
    all_ranked = []
    per_topic_top = []
    for topic, response in topic_batches:
        posts = rank_posts_for_topic(topic, response, config, excluded_candidates, excluded_tweets)
        if not posts:
            continue
        # Attach up to 2 related context posts from the same trend for richer topic framing.
        lead = dict(posts[0])
        lead["related_posts"] = [
            {
                "tweet_id": p["source_tweet_id"],
                "author_username": p["author_username"],
                "impressions": p["impressions"],
                "text": p["text"][:280],
            }
            for p in posts[1:3]
        ]
        per_topic_top.append(lead)
        all_ranked.extend(posts)

    per_topic_top.sort(key=lambda item: (item["impressions"], item["engagement_score"]), reverse=True)
    above_floor = [item for item in per_topic_top if item["impressions"] >= min_impressions]
    chosen_pool = above_floor if above_floor else per_topic_top
    return chosen_pool[:max_items], len(all_ranked), bool(above_floor)


def collect_live(config, bearer_token, max_items, custom_query=None, excluded_candidates=None, excluded_tweets=None):
    exclude_keywords = config.get("exclude_keywords", [])
    language = config.get("language", "ja")
    posts_per_trend = int(config.get("posts_per_trend", 10))
    errors = []
    topics = []

    if custom_query:
        topics = [custom_query.strip()]
    else:
        trends = fetch_trends(config.get("woeid", 23424856), bearer_token)
        # Prefer trends with highest tweet_count when provided, filtering spam/PR trends.
        filtered_trends = [
            t for t in trends
            if t.get("trend_name") and not contains_excluded(t["trend_name"], exclude_keywords)
        ]
        filtered_trends.sort(key=lambda t: int(t.get("tweet_count") or 0), reverse=True)
        topics = [t["trend_name"] for t in filtered_trends[: int(config.get("max_trends_to_inspect", 3))]]

    batches = []
    for topic in topics:
        try:
            q = build_search_query(topic, language=language)
            response = search_recent_posts(q, bearer_token, max_results=posts_per_trend)
            batches.append((topic, response))
        except XAPIError as exc:
            errors.append({"topic": topic, "status": exc.status, "error": str(exc)})

    candidates, inspected_posts, met_floor = select_candidates(
        batches, config, max_items, excluded_candidates, excluded_tweets
    )
    return {
        "schema_version": 1,
        "collected_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "status": "ok",
        "topics_inspected": topics,
        "inspected_posts": inspected_posts,
        "met_impression_floor": met_floor,
        "candidates": candidates,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description="Crawl high-impression X topics for draft generation.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--max-items", type=int, default=None)
    parser.add_argument("--query", default="", help="Optional manual topic query instead of Japan trends")
    parser.add_argument("--exclude-existing-issues", action="store_true")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--fixture-file", type=Path, help="Offline JSON fixture with topic_batches for testing")
    parser.add_argument("--skip-if-unconfigured", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    config = json.loads(args.config.read_text(encoding="utf-8"))
    max_items = args.max_items if args.max_items is not None else int(config.get("max_items_per_run", 1))
    excluded_candidates, excluded_tweets = (set(), set())
    if args.exclude_existing_issues and args.repo:
        excluded_candidates, excluded_tweets = load_existing_issue_markers(args.repo)

    if args.fixture_file:
        fixture = json.loads(args.fixture_file.read_text(encoding="utf-8"))
        batches = [(row["topic"], row["response"]) for row in fixture.get("topic_batches", [])]
        candidates, inspected_posts, met_floor = select_candidates(
            batches, config, max_items, excluded_candidates, excluded_tweets
        )
        result = {
            "schema_version": 1,
            "collected_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "status": "ok_fixture",
            "topics_inspected": [t for t, _ in batches],
            "inspected_posts": inspected_posts,
            "met_impression_floor": met_floor,
            "candidates": candidates,
            "errors": [],
        }
    else:
        bearer = os.environ.get("X_BEARER_TOKEN", "").strip()
        if not bearer:
            if args.skip_if_unconfigured:
                result = {
                    "schema_version": 1,
                    "collected_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                    "status": "skipped_missing_credentials",
                    "topics_inspected": [],
                    "inspected_posts": 0,
                    "met_impression_floor": False,
                    "candidates": [],
                    "errors": [],
                    "note": "X_BEARER_TOKEN is not configured; skipped X crawl safely.",
                }
            else:
                raise SystemExit("X_BEARER_TOKEN environment variable is required (or pass --skip-if-unconfigured)")
        else:
            result = collect_live(
                config,
                bearer,
                max_items,
                custom_query=args.query.strip() or None,
                excluded_candidates=excluded_candidates,
                excluded_tweets=excluded_tweets,
            )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": result["status"],
                "topics_inspected": len(result["topics_inspected"]),
                "inspected_posts": result["inspected_posts"],
                "selected_candidates": len(result["candidates"]),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
