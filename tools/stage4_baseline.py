"""第4段階 4-1：既存のRSS草稿と本人の反応から、比較用の基準値を作る。

入力はすべて読み取りのみ。原本・台帳・過去の分析版は変更しない。
- Issue写し：GitHub REST API の rss-agent Issue 一覧（JSONL）。`freeze` で必要項目だけの写しを固定する。
- data/publication_events.jsonl：本人コメントからの取込履歴
- data/rss_draft_dispositions.jsonl：2026-11-12以降のCloseによる採否

使い方:
  gh api --paginate "repos/Xyngwie/-text/issues?labels=rss-agent&state=all&per_page=100" \
    --jq '.[] | {number,state,created_at,closed_at,title,body}' > /tmp/rss_issues.jsonl
  python3 tools/stage4_baseline.py freeze --issues /tmp/rss_issues.jsonl --output data/stage4/rss_drafts_YYYYMMDD.jsonl
  python3 tools/stage4_baseline.py report --drafts data/stage4/rss_drafts_YYYYMMDD.jsonl --output analysis/stage4/baseline_YYYYMMDD.json
"""
import argparse
import collections
import difflib
import hashlib
import json
import re
import statistics
from pathlib import Path

from publication_calibration import comparison_text
from reviewed_feedback import is_verdict_event, load_verdict_keys

ROOT = Path(__file__).resolve().parents[1]
EVENTS = ROOT / 'data/publication_events.jsonl'
DISPOSITIONS = ROOT / 'data/rss_draft_dispositions.jsonl'
CALIBRATION = ROOT / 'analysis/v040/publication_pairs.json'
CLOSE_RULE_START = '2026-11-12T11:59:51Z'  # 91d8147：Closeを採否の区切りにした時点

# 生成条件が変わったコミット（UTC）。草稿の作成時刻で区分し、区分をまたぐ比較を避ける。
ERAS = [
    ('E0', '2026-10-17T00:00:00Z', 'v017開始〜校正例なし'),
    ('E1', '2026-10-24T13:55:24Z', '6acf009 v039校正例を生成に投入（強度の乱択は14:03から）'),
    ('E2', '2026-11-12T11:35:46Z', '061d06b ポーカーの切り口を抽選'),
    ('E3', '2026-11-16T18:43:23Z', '8a588b1 実験政治枠の注記を指示から削除'),
    ('E4', '2026-11-28T10:14:06Z', '16229df 運用方針の整理とv040参照への統一'),
]
CHIGAUKA = '違うか？'


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def era_of(created_at):
    label = None
    for name, start, _ in ERAS:
        if created_at >= start:
            label = name
    return label


def parse_issue(issue):
    body = issue['body'] or ''
    def tag(name):
        m = re.search(rf'<!-- {name}:(.*?) -->', body)
        return m.group(1).strip() if m else None
    m = re.search(r'## 本人確認前の初稿.*?\n```text\n(.*?)\n```', body, re.S)
    if not m:
        raise ValueError(f'Issue {issue["number"]}: 初稿が見つからない')
    draft = m.group(1)
    if tag('draft-sha256') and sha(draft) != tag('draft-sha256'):
        raise ValueError(f'Issue {issue["number"]}: 初稿ハッシュ不一致')
    angle = re.search(r'切り口の抽選: (.*)', body)
    explore = re.search(r'探索条件: (.*)', body)
    return dict(issue_number=issue['number'], candidate_id=tag('candidate-id'),
                state=issue['state'], created_at=issue['created_at'], closed_at=issue['closed_at'],
                intensity=float(tag('draft-intensity')) if tag('draft-intensity') else None,
                track=tag('track'), angle=angle.group(1).strip() if angle else None,
                exploration=explore.group(1).strip() if explore else None,
                draft=draft, draft_sha256=sha(draft), issue_body_sha256=sha(body))


def freeze(args):
    if args.output.exists():
        raise ValueError('既存の写しは上書きしない')
    rows = sorted((parse_issue(i) for i in read_jsonl(args.issues)), key=lambda r: r['issue_number'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows),
                           encoding='utf-8')
    print(f'{len(rows)}件を固定: {args.output}')


def similarity(a, b):
    a, b = comparison_text(a), comparison_text(b)
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def owner_finals(events, verdict_keys):
    """Issueごとの本人確定文（最後の承諾が指す本文）。判定だけのコメントは除く。"""
    by_record = collections.defaultdict(list)
    for e in events:
        by_record[e['record_id']].append(e)
    finals = {}
    for rows in by_record.values():
        draft = next((e for e in rows if e['event_type'] == 'draft_created'), None)
        if not draft:
            continue
        number = draft['issue_number']
        texts = {draft['content_sha256']: draft['content']}
        for e in rows:
            if e['event_type'] == 'user_revised' and not is_verdict_event(verdict_keys, number, e):
                texts[e['content_sha256']] = e['content']
        approvals = [e for e in rows if e['event_type'] == 'user_approved'
                     and not is_verdict_event(verdict_keys, number, e)]
        final = next((texts.get(a['approved_content_sha256']) for a in reversed(approvals)
                      if a['approved_content_sha256'] in texts), None)
        finals[number] = dict(final=final, commented=True,
                              published=any(e['event_type'] == 'published' for e in rows))
    return finals


REWRITE_BELOW = 0.5  # これ未満は初稿の手直しではなく本人の書き直しとして数える


def summarize(rows):
    n = len(rows)
    with_final = [r for r in rows if r['final'] is not None]
    adopted = [r for r in with_final if r['draft'].strip()]  # 空の初稿は比較から外す
    sims = [r['similarity'] for r in adopted]
    with_q = [r for r in adopted if CHIGAUKA in r['draft']]
    return dict(
        drafts=n,
        empty_drafts=sum(not r['draft'].strip() for r in rows),
        owner_commented=sum(r['commented'] for r in rows),
        owner_final=len(with_final),
        final_on_empty_draft=len(with_final) - len(adopted),
        final_unchanged=sum(r['similarity'] == 1.0 for r in adopted),
        final_edited=sum(REWRITE_BELOW <= r['similarity'] < 1.0 for r in adopted),
        final_rewritten=sum(r['similarity'] < REWRITE_BELOW for r in adopted),
        similarity_median=round(statistics.median(sims), 3) if sims else None,
        similarity_mean=round(statistics.mean(sims), 3) if sims else None,
        published_reported=sum(r['published'] for r in rows),
        drafts_with_chigauka=sum(CHIGAUKA in r['draft'] for r in rows),
        finals_where_draft_had_chigauka=len(with_q),
        chigauka_kept_in_final=sum(CHIGAUKA in r['final'] for r in with_q),
    )


def report(args):
    if args.output.exists():
        raise ValueError('既存の基準値は上書きしない')
    drafts = read_jsonl(args.drafts)
    events = read_jsonl(EVENTS)
    dispositions = {d['issue_number']: d for d in read_jsonl(DISPOSITIONS)}
    finals = owner_finals(events, load_verdict_keys())
    calibration_issues = {p['issue_number'] for p in json.loads(CALIBRATION.read_text())['pairs']}

    rows = []
    for d in drafts:
        f = finals.get(d['issue_number'], dict(final=None, commented=False, published=False))
        disp = dispositions.get(d['issue_number'])
        final = f['final']
        if disp and disp['disposition'] == 'adopted':
            final = disp['manuscripts'][-1]['content']
        rows.append(dict(d, era=era_of(d['created_at']), final=final, commented=f['commented'],
                         published=f['published'], disposition=disp['disposition'] if disp else None,
                         in_calibration=d['issue_number'] in calibration_issues,
                         similarity=round(similarity(d['draft'], final), 4) if final else None))

    def group(key):
        out = collections.defaultdict(list)
        for r in rows:
            out[key(r)].append(r)
        return {str(k): summarize(v) for k, v in sorted(out.items(), key=lambda kv: str(kv[0]))}

    close_era = [r for r in rows if r['closed_at'] and r['closed_at'] >= CLOSE_RULE_START]
    close_counts = collections.Counter(r['disposition'] or 'closed_unrecorded' for r in close_era)
    judged = close_counts['adopted'] + close_counts['rejected']
    intensity_bins = lambda r: None if r['intensity'] is None else ('1.50-1.99' if r['intensity'] < 2 else '2.00-2.50')

    result = dict(
        schema_version=1,
        status='stage4_1_baseline_retrospective_not_unseen_test',
        input_files={str(p.relative_to(ROOT)): sha(p.read_text(encoding='utf-8'))
                     for p in (EVENTS, DISPOSITIONS, CALIBRATION, args.drafts.resolve())},
        eras=[dict(id=i, start=s, note=n) for i, s, n in ERAS],
        notes=[
            'Close前（2026-11-12より前）の未コメント草稿は不採用と確定していない。採用率は Close 以後の判定分だけで出す。',
            '類似度は publication_calibration.comparison_text で URL・空白・AI注記を除いた文字列の difflib 比。意味や好みの判定ではない。',
            f'類似度 {REWRITE_BELOW} 未満は「書き直し」、1.0未満は「修整」、1.0は「そのまま」。空の初稿に付いた本人文は比較から外す。',
            'Close前の確定文には、初稿への批評・質問が確定文として取り込まれた例が混ざりうる（analysis/feedback_learning_implementation_check.md）。書き直しの件数は上限値として読む。',
            '校正例18件（in_calibration）は生成に使った既読資料なので、将来の未見検証には含めない。',
        ],
        overall=summarize(rows),
        close_era=dict(closed=len(close_era), counts=dict(close_counts),
                       adoption_rate=round(close_counts['adopted'] / judged, 3) if judged else None,
                       open_now=sum(r['state'] == 'open' for r in rows)),
        by_era=group(lambda r: r['era']),
        by_track=group(lambda r: r['track']),
        by_angle=group(lambda r: r['angle']),
        by_intensity=group(intensity_bins),
        by_calibration_membership=group(lambda r: 'calibration_pair' if r['in_calibration'] else 'other'),
        records=[{k: r[k] for k in ('issue_number', 'era', 'track', 'angle', 'intensity', 'state',
                                    'commented', 'disposition', 'published', 'in_calibration',
                                    'similarity', 'draft_sha256')} for r in rows],
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: result[k] for k in ('overall', 'close_era', 'by_era', 'by_track', 'by_angle', 'by_intensity')},
                     ensure_ascii=False, indent=1))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('freeze')
    p.add_argument('--issues', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.set_defaults(func=freeze)
    p = sub.add_parser('report')
    p.add_argument('--drafts', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.set_defaults(func=report)
    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
