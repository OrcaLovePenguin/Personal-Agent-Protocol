"""Regression checks for the acceptance verdict, independent of endpoint code."""

import unittest

from run import batch_mismatches


class PerRequestEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.expected = {"r1": "Word count: 2.", "r2": "Word count: 4."}
        self.orders = []
        self.results = []
        self.reports = []
        for request, report in self.expected.items():
            order, ref = f"{request}-order", f"{request}-report"
            self.orders.append(dict(request=request, id=order, reportRef=ref,
                                    stage="completed", invocations=1, report=report))
            target = dict(requestId=request, orderId=order)
            self.results.append(dict(target, resultRef=ref, outcome="success", basis="withoutWeb"))
            self.reports.append(dict(target=target, kind="report", ref=ref, content={"text": report}))

    def mismatches(self):
        return batch_mismatches(self.expected, self.orders, self.results, self.reports)

    def test_matching_evidence_passes(self):
        self.assertEqual(self.mismatches(), {})

    def test_missing_and_double_invocation_do_not_cancel_out(self):
        self.orders[0]["invocations"] = 0
        self.orders[1]["invocations"] = 2
        self.assertEqual(set(self.mismatches()), {"r1", "r2"})

    def test_constant_worker_fails_on_different_authored_text(self):
        self.orders[1]["report"] = self.expected["r1"]
        self.reports[1]["content"]["text"] = self.expected["r1"]
        self.assertEqual(set(self.mismatches()["r2"]), {"ledgerReport", "hostReport"})

    def test_wrong_result_identity_does_not_pass(self):
        self.results[1]["orderId"] = self.orders[0]["id"]
        self.assertEqual(set(self.mismatches()["r2"]), {"resultOrder"})


if __name__ == "__main__":
    unittest.main()
