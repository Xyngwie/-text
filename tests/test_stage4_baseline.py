import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from stage4_baseline import ERAS, era_of, parse_issue, sha, summarize

BODY = """<!-- rss-agent:v1 -->
<!-- candidate-id:rss-x -->
<!-- draft-sha256:{h} -->
<!-- draft-intensity:2.10 -->
<!-- track:normal -->

切り口の抽選: 通常の選択

## 本人確認前の初稿（強度2.10）

```text
{d}
```
"""


class Stage4BaselineTests(unittest.TestCase):
    def test_parse_issue_checks_draft_hash(self):
        draft = '一行目。\n\n違うか？'
        issue = dict(number=1, state='open', created_at='2026-11-20T00:00:00Z', closed_at=None,
                     body=BODY.format(h=sha(draft), d=draft))
        row = parse_issue(issue)
        self.assertEqual(row['draft'], draft)
        self.assertEqual(row['intensity'], 2.10)
        self.assertEqual(row['angle'], '通常の選択')
        issue['body'] = BODY.format(h=sha('別文'), d=draft)
        with self.assertRaises(ValueError):
            parse_issue(issue)

    def test_eras_are_ordered_and_assigned(self):
        starts = [s for _, s, _ in ERAS]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(era_of('2026-10-24T13:55:23Z'), 'E0')
        self.assertEqual(era_of('2026-10-24T13:55:24Z'), 'E1')

    def test_summary_separates_unchanged_edited_rewritten_and_empty(self):
        base = dict(commented=True, published=False)
        rows = [dict(base, draft='a', final='a', similarity=1.0),
                dict(base, draft='a', final='b', similarity=0.8),
                dict(base, draft='a 違うか？', final='c', similarity=0.1),
                dict(base, draft='', final='d', similarity=0.0),
                dict(base, draft='e', final=None, similarity=None, commented=False)]
        s = summarize(rows)
        self.assertEqual((s['final_unchanged'], s['final_edited'], s['final_rewritten']), (1, 1, 1))
        self.assertEqual((s['empty_drafts'], s['final_on_empty_draft']), (1, 1))
        self.assertEqual(s['chigauka_kept_in_final'], 0)

    def test_committed_baseline_matches_frozen_drafts(self):
        result = json.loads((ROOT / 'analysis/stage4/baseline_20261129.json').read_text())
        drafts = (ROOT / 'data/stage4/rss_drafts_20261129.jsonl').read_text(encoding='utf-8')
        self.assertEqual(result['input_files']['data/stage4/rss_drafts_20261129.jsonl'], sha(drafts))
        self.assertEqual(result['overall']['drafts'], len(drafts.splitlines()))


if __name__ == '__main__':
    unittest.main()
