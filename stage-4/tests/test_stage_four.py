import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from exposure.service import Service
from test_contract import ContractFixture, credential, fixture_token, initial_setup


def bounds(fixed):
    return [{"introduced": None, "fixed": fixed}]


class StageFourTests(ContractFixture):
    def exposures_at(self, day=None, known=None):
        query = "" if day is None else f"?as_of={day}"
        if known is not None:
            query += f"&known={known}"
        return self.get("/exposures" + query)["exposures"]

    def test_c03_c08_c13_c14_c15_revision_wire_validation_and_replay(self):
        self.release()
        self.scan()
        published = self.publish(day=1)
        self.assertEqual((published["amended_day"], published["withdrawn_day"]), (None, None))
        amend = "/advisories/ADV/amendments"
        withdraw = "/advisories/ADV/withdrawal"
        for body in ({"day": 2}, {"day": 2, "severity": None}, {"day": 2, "severity": True},
                     {"day": 2, "severity": 101}, {"day": 2, "ranges": []}, {"day": 2, "ranges": bounds("1.0")},
                     {"day": 2, "ranges": [{"introduced": None, "fixed": None, "other": None}]},
                     {"day": 2, "severity": 40, "likelihood": 1}):
            self.assert_error(self.post(amend, "feed", body), 422, "validation_failed")
        self.assert_error(self.post(withdraw, "feed", {"day": 2, "severity": 0}), 422, "validation_failed")
        self.assert_error(self.request("POST", amend, "ops", raw=b"{"), 403, "forbidden")
        self.assert_error(self.request("POST", "/advisories/absent/amendments", "feed", raw=b"{"), 404, "not_found")
        body = {"day": 3, "severity": 40}
        self.assert_error(self.request("POST", amend, "feed", body), 422, "validation_failed")
        amended = self.post(amend, "feed", body, "amend")
        self.assertEqual(amended, (200, {"advisory": dict(published, severity=40, amended_day=3)}))
        self.assertEqual(self.exposures_at(2)[0]["fix_by"], 8)
        self.assertEqual((self.exposures_at()[0]["opened_day"], self.exposures_at()[0]["fix_by"]), (1, 91))
        self.assertEqual(self.post(withdraw, "feed", {"day": 4}, "withdraw"),
                         (200, {"advisory": dict(amended[1]["advisory"], withdrawn_day=4)}))
        self.assertEqual(self.get("/advisories/ADV")["advisory"]["withdrawn_day"], 4)
        self.assertEqual(self.exposures_at(), [])
        self.assertEqual(self.post(amend, "feed", body, "amend"), amended)
        self.assert_error(self.post(amend, "feed", dict(body, severity=99), "amend"), 409, "idempotency_key_reuse")
        self.assert_error(self.post(amend, "feed", body), 409, "stale_time")
        for path, body in ((amend, {"day": 4, "severity": 4}), (withdraw, {"day": 4}),
                           ("/advisories/ADV/exploited", {"day": 4})):
            self.assert_error(self.post(path, "feed", body), 409, "withdrawn")

    def test_c10_c18_c21_c22_c25_c26_late_scans_recompute_moments_and_cutoffs(self):
        self.release()
        self.release("3.0.0")
        self.publish(day=1)
        self.scan(day=2)
        self.assertEqual(self.post("/advisories/ADV/amendments", "feed", {"day": 5, "ranges": bounds("3.0.0")})[0], 200)
        latest = self.scan(day=10)
        self.assertEqual(self.exposures_at()[0]["opened_day"], 2)
        self.assert_error(self.post("/releases", "feed", {"day": 90, "version": "1.0.0", "package": "pkg"}),
                          409, "already_released")
        self.assertEqual(self.scan("3.0.0", day=6), latest)
        self.assertEqual(self.exposures_at(10, 10)[0]["opened_day"], 10)
        self.assertEqual(self.post("/plans", "ops", {"day": 14, "slots": 0}, "plan")[0], 201)
        self.assertEqual(self.scan(day=6), latest)
        self.assertEqual(self.exposures_at()[0]["opened_day"], 6)
        self.assertEqual(self.exposures_at(6, 10), [])
        self.assertEqual(self.exposures_at(10, 10)[0]["opened_day"], 10)
        self.assertEqual(self.exposures_at(10, 14)[0]["opened_day"], 6)
        self.assertEqual(self.get("/deployments/dep-a?as_of=6")["deployment"]["last_scan_day"], 6)
        self.assertEqual(self.get("/deployments/dep-a")["deployment"], latest)
        self.assertEqual(self.scan(None, day=0), latest)
        self.assertEqual(self.post("/plans", "ops", {"day": 15, "slots": 0})[0], 201)
        self.assert_error(self.post("/deployments/dep-a/scans", "scanner", {"day": 0, "packages": []}),
                          409, "stale_time")
        self.assertEqual(self.post("/plans", "ops", {"day": 14, "slots": 0}, "plan")[0], 201)
        self.assertEqual(self.get("/summary")["day"], 15)

    def test_c16_c24_c25_c26_c29_late_flags_known_validation_and_risk(self):
        self.release()
        self.scan()
        self.publish(day=2)
        self.assertEqual(self.post("/deployments/dep-a/changes", "ops", {"day": 10, "criticality": 4})[0], 200)
        path = "/advisories/ADV/exploited"
        for since in (None, True, -1, 13, 5.0):
            self.assert_error(self.post(path, "feed", {"day": 12, "since": since}), 422, "validation_failed")
        self.assert_error(self.post(path, "feed", {"day": 12, "since": 1}), 409, "before_publication")
        flagged = self.post(path, "feed", {"day": 12, "since": 3}, "flag")
        self.assertEqual((flagged[0], flagged[1]["advisory"]["exploited_day"]), (200, 3))
        self.assert_error(self.post(path, "feed", {"day": 12}), 409, "already_exploited")
        self.assertEqual(self.post(path, "feed", {"day": 12, "since": 3}, "flag"), flagged)
        self.assertFalse(self.exposures_at(2)[0]["exploited"])
        self.assertTrue(self.exposures_at(3)[0]["exploited"])
        self.assertFalse(self.exposures_at(3, 11)[0]["exploited"])
        self.assertTrue(self.exposures_at(3, 12)[0]["exploited"])
        self.assertEqual(self.get("/summary?as_of=10&known=11"),
                         {"day": 10, "open_exposures": 1, "overdue": 1, "exploited_open": 0, "risk": 1800})
        self.assertEqual(self.get("/summary?as_of=10")["risk"], 18000)
        for base in ("/summary", "/exposures"):
            for query in ("known=0", "as_of=4&known=3", "as_of=2&known=13", "as_of=2&known=null",
                          "as_of=2&known=", "as_of=2&known=3&known=4", "as_of=13&known=12"):
                self.assert_error(self.request("GET", f"{base}?{query}", "ops"), 422, "validation_failed")
        self.assert_error(self.request("GET", "/deployments/dep-a?as_of=2&known=3", "ops"), 422,
                          "validation_failed")
        self.assert_error(self.request("GET", "/exposures?deployment_id=absent&limit=-1&as_of=x&known=x", "ops"),
                          404, "not_found")
        self.assertEqual(len(self.get("/exposures?as_of=3&known=12&limit=1", "team-a")["exposures"]), 1)
        self.assertEqual(self.get("/exposures?as_of=3&known=12", "team-b")["exposures"], [])

    def test_c27_c28_c29_c31_c32_acceptance_covers_reopening_and_expires(self):
        self.release()
        self.release("2.0.0")
        self.publish()
        self.scan()
        self.post("/advisories/ADV/exploited", "feed", {"day": 8})
        body = {"deployment_id": "dep-a", "advisory_id": "ADV", "day": 8, "until": 18}
        path = "/acceptances"
        for change in ({"until": True}, {"until": None}, {"until": 7}, {"day": False}, {"advisory_id": " "},
                       {"extra": 1}):
            self.assert_error(self.post(path, "team-a", body | change), 422, "validation_failed")
        self.assert_error(self.post(path, "team-b", body), 404, "not_found")
        self.assert_error(self.post(path, "team-a", body | {"advisory_id": "ABSENT"}), 409, "not_exposed")
        self.assert_error(self.post(path, "scanner", body), 403, "forbidden")
        accepted = (201, {"acceptance": {"deployment_id": "dep-a", "advisory_id": "ADV", "from": 8, "until": 18}})
        self.assertEqual(self.post(path, "team-a", body, "risk"), accepted)
        self.assertEqual(self.get("/summary"),
                         {"day": 8, "open_exposures": 1, "overdue": 0, "exploited_open": 1, "risk": 0})
        self.assertIsNone(self.exposures_at(7)[0]["accepted_until"])
        self.assertEqual(self.post(path, "ops", body | {"day": 9, "until": 15})[0], 201)
        self.scan("2.0.0", day=10)
        self.assert_error(self.post(path, "ops", body | {"day": 10}), 409, "not_exposed")
        self.scan(day=11)
        self.assertEqual(self.exposures_at()[0]["accepted_until"], 18)
        self.assertEqual(self.post("/plans", "ops", {"day": 14, "slots": 1})[1]["plan"]["upgrades"], [])
        self.scan(day=18)
        self.assertEqual(self.exposures_at()[0]["accepted_until"], 18)
        plan = self.post("/plans", "ops", {"day": 21, "slots": 1})
        self.assertEqual(plan[1]["plan"]["upgrades"],
                         [{"deployment_id": "dep-a", "ecosystem": "plain", "package": "pkg", "version": "2.0.0"}])
        exposure = self.exposures_at()[0]
        self.assertEqual((exposure["opened_day"], exposure["accepted_until"], exposure["version"]), (11, None, "1.0.0"))
        self.assertTrue(exposure["overdue"])
        self.assertEqual(self.post(path, "team-a", body, "risk"), accepted)

    def test_c09_c23_c33_transfer_and_restart_preserve_arrivals_and_provenance(self):
        for package, requirements in (("lib", []), ("app", [{"package": "lib", "range": bounds(None)[0]}])):
            result = self.post("/releases", "feed", {"day": 0, "package": package, "version": "1.0.0",
                                                    "requires": requirements})
            self.assertEqual(result[0], 201)
        self.publish(package="lib", day=1)
        scan = "/deployments/dep-a/scans"
        lib = {"package": "lib", "version": "1.0.0"}
        app = {"package": "app", "version": "1.0.0"}
        self.post(scan, "scanner", {"day": 4, "packages": [lib]})
        self.post("/plans", "ops", {"day": 6, "slots": 0})
        late = {"day": 3, "packages": [app, lib]}
        results = []
        with ThreadPoolExecutor(max_workers=10) as threads:
            results.extend(threads.map(lambda _: self.post(scan, "scanner", late, "late"), range(20)))
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(results[0][1]["deployment"]["last_scan_day"], 4)
        self.assertEqual(self.exposures_at(3)[0]["via"], ["app"])
        self.assertEqual(self.exposures_at(3, 4), [])
        self.assertEqual(self.exposures_at()[0]["via"], ["lib"])
        self.assertEqual(self.post("/acceptances", "team-a", {"day": 6, "deployment_id": "dep-a",
                                                             "advisory_id": "ADV", "until": 10})[0], 201)
        snapshot = self.get("/_test/export", role=None)
        expected = [self.exposures_at(3), self.exposures_at(3, 4), self.exposures_at()]
        invalid = json.loads(snapshot)
        invalid["payload"]["pre_stage_four_events"] = True
        self.assert_error(self.request("POST", "/_test/import", body=invalid), 422, "validation_failed")
        self.assertEqual(self.get("/_test/export", role=None), snapshot)
        self.assertEqual(self.request("POST", "/_test/import", raw=snapshot), (204, None))
        self.service.close()
        self.service = Service(self.path)
        self.assertEqual([self.exposures_at(3), self.exposures_at(3, 4), self.exposures_at()], expected)
        self.assertEqual(self.post(scan, "scanner", late, "late"), results[0])
        self.assertEqual(self.get("/_test/export", role=None), snapshot)

    def test_c34_actual_legacy_transfers_preserve_advisory_and_refusal_replays(self):
        script = """
import json, sys
from exposure.service import Service

service = Service(":memory:")
results = []
for path, authorization, key, body in json.load(sys.stdin):
    results.append(service.handle("POST", path, authorization=authorization, key=key,
                                  raw=json.dumps(body).encode()))
exported = json.loads(service.handle("GET", "/_test/export")[1])
json.dump([results, exported], sys.stdout)
service.close()
"""
        advisory = {"day": 2, "package": "pkg", "advisory_id": "ADV",
                    "ranges": bounds("2.0.0"), "severity": 70, "likelihood": 0}
        flag = "/advisories/ADV/exploited"
        release = {"day": 5, "package": "pkg", "version": "1.0.0"}
        requests = [
            ("/_test/reset", None, None, initial_setup()),
            ("/advisories", credential("feed"), "adv", advisory),
            (flag, credential("feed"), "flag", {"day": 3}),
            ("/tokens", credential("ops"), "rotated", {"day": 4, "role": "feed", "token": fixture_token("new")}),
            ("/releases", credential("new"), "release", release),
            ("/releases", credential("new"), "refusal", dict(release, day=6)),
            ("/plans", credential("ops"), "plan", {"day": 7, "slots": 0}),
        ]
        root = Path(__file__).resolve().parents[2]
        for stage in (1, 2, 3):
            with self.subTest(stage=stage):
                output = subprocess.run([sys.executable, "-B", "-c", script], cwd=root / f"stage-{stage}",
                                        input=json.dumps(requests).encode(), check=True, capture_output=True, timeout=10)
                results, snapshot = json.loads(output.stdout)
                self.assertEqual(self.request("POST", "/_test/import", body=snapshot), (204, None))
                for index in (1, 2, 4, 5):
                    path, _, key, body = requests[index]
                    self.assertEqual(self.post(path, "new", body, key), tuple(results[index]))
                current = self.get("/advisories/ADV")["advisory"]
                self.assertEqual((current["exploited_day"], current["amended_day"], current["withdrawn_day"]),
                                 (3, None, None))
                status, _ = self.request("GET", "/summary?as_of=6", "ops")
                self.assertEqual(status, 422 if stage == 2 else 200)
                self.assert_error(self.request("GET", "/summary?as_of=6&known=6", "ops"), 422, "validation_failed")
                self.assertEqual(self.get("/summary?as_of=7&known=7")["day"], 7)
                self.assert_error(self.post("/deployments/dep-a/scans", "scanner", {"day": 6, "packages": []}),
                                  409, "stale_time")
                self.scan(day=7)
                self.assertIsNone(self.exposures_at()[0]["accepted_until"])
