#!/usr/bin/env python3
"""Minimal pure-stdlib X API v2 client (Bearer read + OAuth 1.0a / OAuth 2.0 write)."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.x.com/2"


class XAPIError(RuntimeError):
    def __init__(self, status, message, body=""):
        super().__init__(f"X API HTTP {status}: {message}")
        self.status = status
        self.body = body


def _percent_encode(value):
    return urllib.parse.quote(str(value), safe="-._~")


def build_oauth1_header(
    method,
    url,
    api_key,
    api_secret,
    access_token,
    access_token_secret,
    query_params=None,
    *,
    nonce=None,
    timestamp=None,
):
    """Build RFC 5849 OAuth 1.0a Authorization header for X API v2 requests."""
    parsed = urllib.parse.urlsplit(url)
    base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    oauth_params = {
        "oauth_consumer_key": api_key,
        "oauth_nonce": nonce or secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time()) if timestamp is None else timestamp),
        "oauth_token": access_token,
        "oauth_version": "1.0",
    }
    signature_params = list(oauth_params.items())
    for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        signature_params.append((key, value))
    if query_params:
        for key, value in query_params.items():
            signature_params.append((key, value))

    encoded = sorted((_percent_encode(k), _percent_encode(v)) for k, v in signature_params)
    param_string = "&".join(f"{k}={v}" for k, v in encoded)
    base_string = "&".join(
        [
            method.upper(),
            _percent_encode(base_url),
            _percent_encode(param_string),
        ]
    )
    signing_key = f"{_percent_encode(api_secret)}&{_percent_encode(access_token_secret)}"
    digest = hmac.new(signing_key.encode("utf-8"), base_string.encode("utf-8"), hashlib.sha1).digest()
    oauth_params["oauth_signature"] = base64.b64encode(digest).decode("ascii")
    header_fields = ", ".join(
        f'{_percent_encode(k)}="{_percent_encode(v)}"' for k, v in sorted(oauth_params.items())
    )
    return f"OAuth {header_fields}"


def _request_json(method, url, headers, payload=None, timeout=30):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = dict(headers)
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        message = exc.reason
        try:
            err = json.loads(raw)
            message = err.get("detail") or err.get("title") or err.get("error") or message
        except json.JSONDecodeError:
            pass
        raise XAPIError(exc.code, message, body=raw) from None


def fetch_trends(woeid, bearer_token, timeout=30):
    """Fetch trending topics for a WOEID (Japan = 23424856)."""
    if not bearer_token:
        raise ValueError("X_BEARER_TOKEN is required")
    url = f"{API_BASE}/trends/by/woeid/{int(woeid)}"
    headers = {"Authorization": f"Bearer {bearer_token}"}
    data = _request_json("GET", url, headers, timeout=timeout)
    return data.get("data", [])


def search_recent_posts(query, bearer_token, max_results=10, sort_order="relevancy", timeout=30):
    """Search recent posts (past 7 days) including public_metrics (impression_count, etc.)."""
    if not bearer_token:
        raise ValueError("X_BEARER_TOKEN is required")
    bounded = max(10, min(100, int(max_results)))
    params = urllib.parse.urlencode(
        {
            "query": query,
            "max_results": str(bounded),
            "sort_order": sort_order,
            "tweet.fields": "created_at,public_metrics,lang,author_id,entities,note_tweet",
            "expansions": "author_id",
            "user.fields": "username,name,verified",
        }
    )
    url = f"{API_BASE}/tweets/search/recent?{params}"
    headers = {"Authorization": f"Bearer {bearer_token}"}
    return _request_json("GET", url, headers, timeout=timeout)


def has_posting_credentials(env=None):
    source = os.environ if env is None else env
    if source.get("X_USER_ACCESS_TOKEN"):
        return True
    required = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")
    return all(bool(source.get(key)) for key in required)


def post_tweet(text, env=None, timeout=30):
    """Post text to X via POST /2/tweets using OAuth 2.0 User Token or OAuth 1.0a credentials."""
    if not text or not text.strip():
        raise ValueError("Tweet text must not be empty")
    source = os.environ if env is None else env
    url = f"{API_BASE}/tweets"
    user_token = source.get("X_USER_ACCESS_TOKEN")
    if user_token:
        headers = {"Authorization": f"Bearer {user_token}"}
    else:
        required = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")
        missing = [k for k in required if not source.get(k)]
        if missing:
            raise ValueError(f"Missing X posting credentials: {', '.join(missing)}")
        auth = build_oauth1_header(
            "POST",
            url,
            source["X_API_KEY"],
            source["X_API_SECRET"],
            source["X_ACCESS_TOKEN"],
            source["X_ACCESS_TOKEN_SECRET"],
        )
        headers = {"Authorization": auth}
    response = _request_json("POST", url, headers, payload={"text": text}, timeout=timeout)
    data = response.get("data") or {}
    post_id = data.get("id")
    if not post_id:
        raise XAPIError(500, "Missing post id in X API response", body=json.dumps(response, ensure_ascii=False))
    posted_text = data.get("text", text)
    return {
        "id": str(post_id),
        "text": posted_text,
        "url": f"https://x.com/i/web/status/{post_id}",
    }


def intent_url(text):
    """Build one-tap X web compose intent URL as a zero-API-cost manual fallback."""
    return "https://x.com/intent/tweet?" + urllib.parse.urlencode({"text": text})
