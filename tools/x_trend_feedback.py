#!/usr/bin/env python3
"""Record X-trend draft revisions, close dispositions, and optionally auto-post on owner Close."""

import argparse
import datetime as dt
import difflib
import json
import os
import re
from pathlib import Path

from import_issue_feedback import atomic_write, comment_parts, event_time
from publication_feedback import DEFAULT_LOG, SCHEMA_VERSION, digest, load_events, validate
from x_api_client import has_posting_credentials, intent_url, post_tweet

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DISPOSITIONS = ROOT / "data/x_trend_dispositions.jsonl"
DEFAULT_DIFFS = ROOT / "data/x_revision_diffs.jsonl"

MARKER_RE = re.compile(r"<!-- candidate-id:(xtrend-[0-9a-f]{20}) -->")
DRAFT_SHA_RE = re.compile(r"<!-- draft-sha256:([0-9a-f]{64}) -->")
INTENSITY_RE = re.compile(r"<!-- draft-intensity:([0-9]+(?:\.[0-9]+)?) -->")
TREND_RE = re.compile(r"<!-- trend-name:([^\n]*?) -->")
TWEET_ID_RE = re.compile(r"<!-- source-tweet-id:(\d+) -->")
DRAFT_RE = re.compile(
    r"## 本人確認前の初稿（強度(?P<intensity>\d+(?:\.\d+)?)）\s+```text\r?\n(?P<text>[\s\S]*?)\r?\n```"
)


def fail(message):
    raise SystemExit(message)


def parse_x_trend_issue(issue):
    labels = {item["name"] for item in issue.get("labels", [])}
    if "x-trend-agent" not in labels:
        fail("Issue does not have the x-trend-agent label")
    body = issue.get("body") or ""
    marker = MARKER_RE.search(body)
    draft_sha = DRAFT_SHA_RE.search(body)
    draft = DRAFT_RE.search(body)
    if not marker or not draft_sha or not draft:
        fail("Issue body is missing fixed x-trend-agent markers")
    content = draft.group("text")
    intensity = float(draft.group("intensity"))
    if not 1.5 <= intensity <= 2.5:
        fail("Draft intensity is outside 1.5..2.5")
    intensity_marker = INTENSITY_RE.search(body)
    if intensity_marker and float(intensity_marker.group(1)) != intensity:
        fail("Draft intensity marker differs from heading")
    if digest(content) != draft_sha.group(1):
        fail("Issue draft does not match its hash marker")
    trend = TREND_RE.search(body)
    tweet = TWEET_ID_RE.search(body)
    return {
        "record_id": marker.group(1),
        "draft": content,
        "intensity": intensity,
        "trend_name": trend.group(1).strip() if trend else "",
        "source_tweet_id": tweet.group(1).strip() if tweet else "",
    }


def _append_jsonl_dedup(path, row, key_field, match_field=None):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []
    if match_field:
        latest = next((r for r in reversed(rows) if r.get(match_field) == row.get(match_field)), None)
        if latest and latest.get(key_field) == row.get(key_field):
            return False
    elif any(r.get(key_field) == row.get(key_field) for r in rows):
        return False
    rows.append(row)
    atomic_write(path, rows)
    return True


def build_disposition_row(meta, issue, owner, owned_comments, manuscripts):
    state = issue.get("state")
    if state not in {"open", "closed"}:
        return None
    disposition = "pending" if state == "open" else ("adopted" if manuscripts else "rejected")
    payload = {
        "schema_version": 1,
        "policy_version": "x-trend-close-v1",
        "candidate_id": meta["record_id"],
        "trend_name": meta["trend_name"],
        "source_tweet_id": meta["source_tweet_id"],
        "issue_number": issue["number"],
        "issue_state": state,
        "issue_body_sha256": digest(issue.get("body") or ""),
        "disposition": disposition,
        "owner_login": owner,
        "closed_at": issue.get("closed_at"),
        "owner_comment_fingerprints": [
            {"id": c["id"], "sha256": digest(c.get("body") or "")} for c in owned_comments
        ],
        "manuscripts": manuscripts if disposition == "adopted" else [],
        "rejection_scope": "draft_only_not_topic_or_belief" if disposition == "rejected" else None,
    }
    payload["decision_sha256"] = digest(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return payload


def build_revision_diff_row(meta, issue, final_text, posted, post_url, recorded_at):
    draft = meta["draft"]
    similarity = round(difflib.SequenceMatcher(None, draft, final_text).ratio(), 4)
    diff_lines = list(
        difflib.unified_diff(
            draft.splitlines(),
            final_text.splitlines(),
            fromfile="ai_draft",
            tofile="owner_final",
            lineterm="",
        )
    )
    payload = {
        "schema_version": 1,
        "record_id": meta["record_id"],
        "issue_number": issue["number"],
        "trend_name": meta["trend_name"],
        "source_tweet_id": meta["source_tweet_id"],
        "draft": draft,
        "draft_sha256": digest(draft),
        "final": final_text,
        "final_sha256": digest(final_text),
        "origin": "copied_ai_draft" if final_text == draft else "owner_revised",
        "similarity": similarity,
        "char_delta": len(final_text) - len(draft),
        "unified_diff": diff_lines,
        "posted": bool(posted),
        "post_url": post_url,
    }
    payload["diff_sha256"] = digest(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    payload["recorded_at"] = recorded_at
    return payload


def validate_x_dispositions(path):
    if not path.exists():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        payload = {k: v for k, v in row.items() if k != "decision_sha256"}
        assert row["decision_sha256"] == digest(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        assert row["policy_version"] == "x-trend-close-v1"
        assert row["disposition"] in {"adopted", "rejected", "pending"}
        assert (row["issue_state"] == "open") == (row["disposition"] == "pending")
        assert bool(row["manuscripts"]) == (row["disposition"] == "adopted")
        for manuscript in row["manuscripts"]:
            assert manuscript["content_sha256"] == digest(manuscript["content"])
        count += 1
    return count


def validate_revision_diffs(path):
    if not path.exists():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        payload = {k: v for k, v in row.items() if k not in {"diff_sha256", "recorded_at"}}
        assert row["diff_sha256"] == digest(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        assert row["draft_sha256"] == digest(row["draft"])
        assert row["final_sha256"] == digest(row["final"])
        assert row["origin"] in {"copied_ai_draft", "owner_revised"}
        count += 1
    return count


def process_x_trend_feedback(
    existing_events,
    issue,
    comments,
    authorized_login,
    actor,
    *,
    auto_post=False,
    env=None,
    poster=post_tweet,
):
    if actor.casefold() != authorized_login.casefold():
        fail("Only the authorized owner may process x-trend feedback")
    meta = parse_x_trend_issue(issue)
    record_id = meta["record_id"]
    draft = meta["draft"]
    intensity = meta["intensity"]
    events = list(existing_events)
    original_count = len(events)

    existing_record = [e for e in events if e.get("record_id") == record_id]
    if existing_record and (
        existing_record[0].get("content_sha256") != digest(draft)
        or existing_record[0].get("issue_number") != issue["number"]
        or existing_record[0].get("intensity") != intensity
    ):
        fail("Existing record does not match this x-trend Issue")

    owned = sorted(
        (c for c in comments if (c.get("user", {}).get("login") or "").casefold() == authorized_login.casefold()),
        key=lambda c: (c.get("created_at") or "", c.get("id") or 0),
    )

    def current_record():
        return [e for e in events if e.get("record_id") == record_id]

    def seen(comment, part):
        fp = digest(comment.get("body") or "")
        return any(
            e.get("issue_comment_id") == comment.get("id")
            and e.get("issue_comment_sha256") == fp
            and e.get("feedback_part") == part
            for e in current_record()
        )

    def append_comment_event(kind, comment, part, **fields):
        events.append(
            {
                "schema_version": SCHEMA_VERSION,
                "event_type": kind,
                "record_id": record_id,
                "recorded_at": event_time(comment.get("updated_at") or comment.get("created_at")),
                "issue_comment_id": comment.get("id"),
                "issue_comment_sha256": digest(comment.get("body") or ""),
                "feedback_part": part,
                **fields,
            }
        )

    manuscripts = []
    revised = False
    for comment in owned:
        final, posted_report, posted_url = comment_parts(comment, reviewed_verdict=False)
        if final is not None:
            manuscripts.append(
                {
                    "comment_id": comment["id"],
                    "comment_body_sha256": digest(comment.get("body") or ""),
                    "content": final,
                    "content_sha256": digest(final),
                    "origin": "copied_ai_draft" if final == draft else "owner_revised",
                }
            )
            if not seen(comment, "final"):
                rec = current_record()
                if not rec:
                    events.append(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "event_type": "draft_created",
                            "record_id": record_id,
                            "recorded_at": event_time(issue.get("created_at")),
                            "content": draft,
                            "content_sha256": digest(draft),
                            "mode": "normal",
                            "intensity": intensity,
                            "generator": "x-trend-agent",
                            "track": "x-trend",
                            "trend_name": meta["trend_name"],
                            "source_tweet_id": meta["source_tweet_id"],
                            "issue_number": issue["number"],
                        }
                    )
                    rec = current_record()
                latest = next(e for e in reversed(rec) if e["event_type"] in {"draft_created", "user_revised"})
                current_sha = latest["content_sha256"]
                if final != latest["content"]:
                    append_comment_event(
                        "user_revised",
                        comment,
                        "final",
                        content=final,
                        content_sha256=digest(final),
                        previous_content_sha256=current_sha,
                        revision_note="Owner supplied final X post text in Issue comment",
                        editor="user",
                    )
                    current_sha = digest(final)
                    revised = True
                last = current_record()[-1]
                if last["event_type"] != "published":
                    append_comment_event(
                        "user_approved",
                        comment,
                        "final",
                        approved_content_sha256=current_sha,
                        destination="x-api-v2",
                        account_label="owner-x-account",
                        execution_time="on-issue-close",
                        attachments=[],
                        approval_text="Owner supplied final X text; closing Issue authorizes posting",
                        issue_number=issue["number"],
                    )
        if posted_report and not seen(comment, "posted"):
            rec = current_record()
            if not rec:
                continue
            latest = next(e for e in reversed(rec) if e["event_type"] in {"draft_created", "user_revised"})
            tail = rec[rec.index(latest) + 1 :]
            if any(e["event_type"] == "published" for e in tail):
                continue
            approval = next((e for e in reversed(tail) if e["event_type"] == "user_approved"), None)
            if not approval:
                continue
            content, sha = latest["content"], latest["content_sha256"]
            ref = posted_url or comment.get("html_url") or f"issue:{issue['number']}#comment-{comment.get('id')}"
            append_comment_event(
                "published",
                comment,
                "posted",
                approved_content_sha256=sha,
                submitted_content=content,
                submitted_content_sha256=sha,
                posted_content=content,
                posted_content_sha256=sha,
                platform_transformed=False,
                destination=approval["destination"],
                account_label=approval["account_label"],
                post_reference=ref,
                post_url=posted_url,
                publication_evidence="owner_report",
                posted_content_verification="owner_report_not_independently_fetched",
                published_at=event_time(comment.get("created_at")),
            )

    disposition_row = build_disposition_row(meta, issue, authorized_login, owned, manuscripts)
    auto_posted_now = False
    post_url = None
    post_status = "not_closed"
    diff_row = None

    rec = current_record()
    if issue.get("state") == "closed":
        if not manuscripts or not rec:
            post_status = "rejected_no_final_text"
        else:
            latest = next(e for e in reversed(rec) if e["event_type"] in {"draft_created", "user_revised"})
            tail = rec[rec.index(latest) + 1 :]
            already_published = next((e for e in reversed(tail) if e["event_type"] == "published"), None)
            approval = next((e for e in reversed(tail) if e["event_type"] == "user_approved"), None)
            final_text = latest["content"]
            final_sha = latest["content_sha256"]

            if already_published:
                post_status = "already_published"
                post_url = already_published.get("post_url") or already_published.get("post_reference")
            elif not approval or approval.get("approved_content_sha256") != final_sha:
                fail("Approved hash does not match current final content")
            elif not auto_post:
                post_status = "saved_auto_post_disabled"
            elif not has_posting_credentials(env):
                post_status = "saved_missing_x_credentials"
            else:
                result = poster(final_text, env=env)
                posted_text = result["text"]
                posted_sha = digest(posted_text)
                now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                events.append(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "event_type": "published",
                        "record_id": record_id,
                        "recorded_at": now,
                        "approved_content_sha256": final_sha,
                        "submitted_content": final_text,
                        "submitted_content_sha256": final_sha,
                        "posted_content": posted_text,
                        "posted_content_sha256": posted_sha,
                        "platform_transformed": posted_sha != final_sha,
                        "destination": approval["destination"],
                        "account_label": approval["account_label"],
                        "post_id": result["id"],
                        "post_reference": result["url"],
                        "post_url": result["url"],
                        "publication_evidence": "x_api_v2_response",
                        "issue_number": issue["number"],
                        "published_at": now,
                    }
                )
                auto_posted_now = True
                post_url = result["url"]
                post_status = "posted_via_x_api"

            diff_row = build_revision_diff_row(
                meta,
                issue,
                final_text,
                posted=bool(auto_posted_now or already_published),
                post_url=post_url,
                recorded_at=event_time(issue.get("closed_at")),
            )

    validate(events)

    final_for_link = manuscripts[-1]["content"] if manuscripts else ""
    summary = {
        "record_id": record_id,
        "issue_number": issue["number"],
        "disposition": disposition_row["disposition"] if disposition_row else None,
        "revised": revised,
        "added_events": len(events) - original_count,
        "post_status": post_status,
        "auto_posted_now": auto_posted_now,
        "post_url": post_url,
        "final_sha256": digest(final_for_link) if final_for_link else None,
        "manual_intent_url": intent_url(final_for_link) if final_for_link else None,
    }
    return events, disposition_row, diff_row, summary


def main():
    parser = argparse.ArgumentParser(description="Accumulate X-trend revisions and optionally auto-post on Issue close.")
    parser.add_argument("--issue-file", type=Path, required=True)
    parser.add_argument("--comments-file", type=Path, required=True)
    parser.add_argument("--authorized-login", required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG)
    parser.add_argument("--dispositions-log", type=Path, default=DEFAULT_DISPOSITIONS)
    parser.add_argument("--diffs-log", type=Path, default=DEFAULT_DIFFS)
    parser.add_argument("--auto-post", action="store_true")
    args = parser.parse_args()

    issue = json.loads(args.issue_file.read_text(encoding="utf-8"))
    comments = json.loads(args.comments_file.read_text(encoding="utf-8"))
    existing = load_events(args.log)

    events, disposition_row, diff_row, summary = process_x_trend_feedback(
        existing,
        issue,
        comments,
        args.authorized_login,
        args.actor,
        auto_post=args.auto_post,
        env=os.environ,
    )
    atomic_write(args.log, events)

    if disposition_row is not None:
        # Mirror rss_draft_dispositions: don't log initial pending on open unless reopened after close.
        existing_disps = (
            [json.loads(l) for l in args.dispositions_log.read_text(encoding="utf-8").splitlines() if l.strip()]
            if args.dispositions_log.exists()
            else []
        )
        latest_disp = next((r for r in reversed(existing_disps) if r["candidate_id"] == disposition_row["candidate_id"]), None)
        if not (not latest_disp and disposition_row["disposition"] == "pending"):
            _append_jsonl_dedup(args.dispositions_log, disposition_row, "decision_sha256", match_field="candidate_id")
        validate_x_dispositions(args.dispositions_log)

    if diff_row is not None:
        _append_jsonl_dedup(args.diffs_log, diff_row, "diff_sha256")
        validate_revision_diffs(args.diffs_log)

    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
