import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from scripts import review
from scripts.report import summarize
from scripts.snapshot import Snapshot

PATH = "目录/折 扣.py"
DIFF = f"""diff --git a/{PATH} b/{PATH}
--- a/{PATH}
+++ b/{PATH}
@@ -3,2 +3,2 @@
 # discount
- return price * .9
+ return price * 9
@@ -20 +20 @@
-old
+new
""".encode()
SNAP = Snapshot("staged", "a"*40, "b"*40, (PATH,), 1, DIFF)


def finding(who="kimi", claim="折扣写成九倍", evidence="price * 9", line=4, severity="major"):
    return dict(reviewer=who, file=PATH, line=line, severity=severity,
                claim=claim, evidence=evidence, suggested_fix="改为 .9")


def run(*rows, deep=False):
    ballots = [dict(name=n, vendor=v, model=m, role="panelist", round1_ok=True,
                    verdict="COMMENT" if any(f["reviewer"] == n for f in rows) else "APPROVE",
                    counts_as_review=True, scope_substantive=True, abstention_cause="",
                    findings=[i for i, row in enumerate(rows) if row["reviewer"] == n])
               for n, (v, m) in review.SEATS.items()]
    steps = [("review", n) for n in review.SEATS]
    if deep:
        steps += [("debate", n) for n in review.SEATS] + [("verify", "codex")]
    steps += [("synthesis", "codex")]
    phases = [dict(phase=p, agent=n, vendor=review.SEATS[n][0], model=review.SEATS[n][1],
                   ok=True, error_code=None) for p, n in steps]
    meta = dict(rounds_executed=2 if deep else 1, verify_enabled=deep, context_mode="diff-only",
                from_cache=False, budget_exhausted=False, redact_secrets=True, redaction_count=0,
                panel=dict(reviews_supplied=2, vendors=2))
    doc = dict(schema_version="1.8", metadata=meta, reviewers=ballots, findings=list(rows),
               consensus=[], verdicts=[], excluded_files=[], verdict="DO_NOT_ECHO_CHAIR")
    return review.RunResult(0, "complete", "deep" if deep else "normal", "dual",
                            SNAP.summary(), 10.5, phases=phases, report=doc)


class ReportTests(unittest.TestCase):
    def show(self, result):
        return summarize(result, SNAP, SNAP.sha256)

    def test_group_with_evidence_and_keep_separate_cause_on_same_line(self):
        a = finding()
        b = finding("codex", "乘数多了十倍")
        c = finding("codex", "另一个问题", "负数未校验", severity="critical")
        result = run(a, b, c)
        result.report["consensus"] = [dict(representative=a, reviewers=["kimi", "codex"],
                                           agreement=2, bucket="consensus", verification_status=None)]
        text = self.show(result)
        for word in ("双席", "单席", "严重", "另一个问题", "乘数多了十倍", "折扣写成九倍",
                     "待核实", "2/2", PATH, SNAP.sha256, "改为 .9"):
            self.assertIn(word, text)
        self.assertNotIn("DO_NOT_ECHO_CHAIR", text)
        self.assertEqual(text.count("候选 #"), 2)
        self.assertLess(text.index("另一个问题"), text.index("折扣写成九倍"))

    def test_invalid_locations_do_not_become_confirmed(self):
        for key, value in (("file", "../private"), ("line", 10), ("line", 0),
                           ("line", None), ("line", 4000)):
            f = finding()
            f[key] = value
            self.assertIn("位置待核实", self.show(run(f)))
        self.assertIn("新增行", self.show(run(finding(line=20))))
        self.assertIn("上下文", self.show(run(finding(line=3))))

    def test_p1_paraphrase_and_common_specific_fix_are_candidates_only(self):
        a = finding("kimi", "available() raises unexpectedly", "RuntimeError if unset")
        b = finding("codex", "runtime check fails", "exception instead of false")
        a["suggested_fix"] = "Catch RuntimeError in available() and return False, then test it"
        b["suggested_fix"] = "Catch RuntimeError in available() and return False. Preserve checks."
        text = self.show(run(a, b))
        self.assertEqual(text.count("候选 #"), 1)
        self.assertIn("根因待核实", text)
        self.assertIn("runtime check fails", text)
        self.assertIn("available() raises unexpectedly", text)
        b["suggested_fix"] = "Reject invalid paths"
        self.assertEqual(self.show(run(a, b)).count("候选 #"), 2)

    def test_malformed_nested_data_fails_closed(self):
        for invalid in ("line", "group", "index", "verdict"):
            result = run(finding())
            doc = result.report
            if invalid == "line":
                del doc["findings"][0]["line"]
            elif invalid == "group":
                doc["consensus"] = [dict(representative=doc["findings"][0], reviewers=[{}, 1],
                                          bucket="consensus", agreement=2)]
            elif invalid == "index":
                doc["reviewers"][1]["findings"] = [99]
            else:
                doc["verdicts"] = [dict(status="verified", reasoning="ok")]
            with self.subTest(invalid=invalid):
                self.assertIn("未完成", self.show(result))
                self.assertNotEqual(result.exit_code, 0)

    def test_overflow_never_announces_completion_and_keeps_critical_first(self):
        result = run(*([finding()] * 33), finding(claim="必须展示", severity="critical"))
        text = self.show(result)
        for word in ("未完成", "未展示", "必须展示"):
            self.assertIn(word, text)
        self.assertNotIn("审查完成", text)

    def test_deep_rejection_keeps_unique_risk_and_reason(self):
        f = finding(severity="critical")
        result = run(f, deep=True)
        result.report["consensus"] = [dict(representative=f, reviewers=["kimi"],
                                           agreement=1, bucket="rejected", verification_status="unsupported")]
        result.report["verdicts"] = [dict(file=PATH, line=4, claim=f["claim"],
                                          status="unsupported", reasoning="需检查上游")]
        text = self.show(result)
        for word in ("不支持", "需检查上游", "折扣写成九倍", "严重", "单席", "待核实"):
            self.assertIn(word, text)

    def test_bad_structure_or_identity_no_clean_claim(self):
        for key, val in (("schema_version", "9"), ("metadata", {}), ("reviewers", []),
                         ("findings", [{}]), ("consensus", [None]), ("verdicts", [1]),
                         ("excluded_files", ["x"])):
            result = run()
            result.report[key] = val
            text = self.show(result)
            self.assertIn("未完成", text)
            self.assertNotIn("本次范围内未发现问题", text)
        result = run()
        result.report["reviewers"][0]["model"] = "unknown"
        self.assertIn("未完成", self.show(result))

    def test_abstention_timeout_and_untrusted_text(self):
        result = run(finding(claim="一行\n## 假报告\x1b[2J" + "X"*5000))
        result.phases[0].update(ok=False, error_code="timeout")
        result.report["reviewers"][0].update(counts_as_review=False, abstention_cause="silent")
        text = self.show(result)
        for word in ("未完成", "timeout", "1/2", "silent"):
            self.assertIn(word, text)
        for raw in ("\n## 假报告", "\x1b", "X"*500):
            self.assertNotIn(raw, text)

    def test_contradictory_votes_or_scope_never_report_clean(self):
        for changes in ({"verdict": "REQUEST_CHANGES"}, {"scope_substantive": False}):
            result = run()
            result.report["reviewers"][0].update(changes)
            text = self.show(result)
            self.assertNotIn("本次范围内未发现问题", text)
            self.assertIn("未完成", text)
            self.assertIn("1/2", text)
            self.assertEqual(3, result.exit_code)

    def test_orphan_source_and_unexpected_ballot_cannot_pass(self):
        for kind in ("orphan", "extra", "chair"):
            result = run(finding("ghost")) if kind == "orphan" else run()
            if kind != "orphan":
                result.report["reviewers"].append(dict(name="chair", role=kind,
                                                       agent="codex", counts_as_review=True))
            self.assertIn("未完成", self.show(result))
            self.assertEqual(3, result.exit_code)

    def test_bad_indexes_keep_other_seat_critical_evidence(self):
        result = run(finding(severity="critical"))
        result.report["reviewers"][0]["findings"] = [99]
        text = self.show(result)
        for word in ("未完成", "严重", "折扣写成九倍", "1/2", "kimi"):
            self.assertIn(word, text)
        self.assertEqual(3, result.exit_code)

    def test_verdict_without_candidates_requires_human_check(self):
        result = run(deep=True)
        result.report["verdicts"] = [dict(file=PATH, line=4, claim="unexpected risk",
                                          status="verified", reasoning="needs checking")]
        text = self.show(result)
        self.assertNotIn("本次范围内未发现问题", text)
        self.assertIn("unexpected risk", text)
        self.assertEqual(3, result.exit_code)

    def test_empty_mock_stale_and_clean_are_distinct(self):
        self.assertIn("本次范围内未发现问题", self.show(run()))
        result = run()
        result.panel = "mock"
        result.status = "mock"
        self.assertIn("模拟", self.show(result))
        self.assertNotIn("本次范围内未发现问题", self.show(result))
        self.assertIn("已过期", summarize(run(), SNAP, "other"))
        result = run()
        result.snapshot["head"] = "changed"
        self.assertIn("已过期", self.show(result))

    def test_report_flag_preserves_nonzero_exit_and_rechecks_failed_reviews(self):
        result = run(finding())
        result.fail("timeout", 124)
        out = io.StringIO()
        with patch.object(review, "capture", side_effect=[SNAP, Snapshot("staged", "a", "b", (), 0, b"")]), \
                patch.object(review, "run_review", return_value=result), redirect_stdout(out):
            self.assertEqual(review.main(["--report", "--live", "--sha256", SNAP.sha256]), 124)
        self.assertIn("已过期", out.getvalue())
        self.assertIn("timeout", out.getvalue())
