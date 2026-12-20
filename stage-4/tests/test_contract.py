import hashlib
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exposure.contract import canonical
from exposure.service import Service


def credential(role):
    return " ".join(("Bearer", fixture_token(role)))


def fixture_token(role):
    return ".".join(("fixture", role))


def initial_setup():
    return {
        "teams": [{"team_id": team, "token": fixture_token(team)} for team in ("team-a", "team-b")],
        "deployments": [
            {"deployment_id": "dep-a", "team_id": "team-a", "criticality": 3, "windows": [1, 0]},
            {"deployment_id": "dep-b", "team_id": "team-b", "criticality": 5, "windows": [0]},
        ],
        **{f"{role}_token": fixture_token(role) for role in ("ops", "scanner", "feed")},
    }


class ContractFixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name, "state.sqlite3")
        self.service = Service(self.path)
        self.addCleanup(lambda: self.service.close())
        self.keys = itertools.count()
        self.assertEqual(self.request("POST", "/_test/reset", body=initial_setup()), (204, None))

    def request(self, method, target, role=None, body=None, *, key=None, raw=None):
        path, _, query = target.partition("?")
        return self.service.handle(
            method, path, query, credential(role) if role else None, key,
            raw if raw is not None else json.dumps(body).encode(),
        )

    def post(self, target, role, body, key=None):
        return self.request("POST", target, role, body, key=key if key is not None else f"case-{next(self.keys)}")

    def get(self, target, role="ops"):
        status, body = self.request("GET", target, role)
        self.assertEqual(status, 200, body)
        return body

    def assert_error(self, result, status, code):
        observed, body = result
        self.assertEqual(observed, status, body)
        self.assertEqual(set(body), {"error"})
        self.assertEqual(set(body["error"]), {"code", "message"})
        self.assertEqual(body["error"]["code"], code)
        self.assertTrue(body["error"]["message"])

    def release(self, version="1.0.0", *, package="pkg", day=0):
        body = {"day": day, "package": package, "version": version}
        self.assertEqual(self.post("/releases", "feed", body), (201, {"release": dict(body, ecosystem="plain", requires=[])}))

    def publish(self, identifier="ADV", *, package="pkg", severity=90, day=0, ranges=None):
        body = {
            "day": day, "package": package, "advisory_id": identifier, "severity": severity,
            "likelihood": 120,
            "ranges": ranges if ranges is not None else [{"introduced": None, "fixed": "2.0.0"}],
        }
        status, response = self.post("/advisories", "feed", body)
        self.assertEqual(status, 201, response)
        return response["advisory"]

    def scan(self, version="1.0.0", *, deployment="dep-a", day=0):
        body = {"day": day, "packages": [] if version is None else [{"package": "pkg", "version": version}]}
        status, response = self.post(f"/deployments/{deployment}/scans", "scanner", body)
        self.assertEqual(status, 200, response)
        return response["deployment"]


class ContractTests(ContractFixture):
    def test_c10_c13_c16_latest_scan_and_range_membership(self):
        self.release()
        self.release("2.0.0")
        self.publish()
        self.scan()
        self.assertEqual(len(self.get("/exposures")["exposures"]), 1)
        self.scan("2.0.0")
        self.assertEqual(self.get("/exposures"), {"exposures": [], "has_more": False})
        self.assertEqual(self.get("/deployments/dep-a")["deployment"]["packages"], [
            {"ecosystem": "plain", "package": "pkg", "version": "2.0.0"},
        ])

    def test_c25_plan_uses_windows_and_released_newer_versions_once(self):
        self.release("0.0.1")
        self.release("1.0.0")
        self.release("2.0.0")
        self.scan()
        self.scan(deployment="dep-b")
        self.publish()
        self.publish("DUP")
        self.publish("OTHER", package="other")
        self.assertEqual(self.post("/plans", "ops", {"day": 8, "slots": 20}), (201, {"plan": {
            "day": 8, "slots": 20, "upgrades": [
                {"deployment_id": "dep-a", "ecosystem": "plain", "package": "pkg", "version": "2.0.0"},
            ],
        }}))

    def test_c25_c27_plan_fills_slots_without_changing_installed_versions(self):
        self.release()
        self.release("2.0.0")
        self.scan()
        self.scan(deployment="dep-b")
        self.publish()
        before = self.get("/exposures")
        status, body = self.post("/plans", "ops", {"day": 0, "slots": 2})
        self.assertEqual(status, 201)
        self.assertEqual({item["deployment_id"] for item in body["plan"]["upgrades"]}, {"dep-a", "dep-b"})
        self.assertEqual(self.get("/exposures"), before)

    def test_c16_continuity_and_reopening(self):
        self.release()
        self.release("1.1.0")
        self.release("2.0.0")
        self.scan(day=1)
        self.publish(day=2)
        self.scan("1.1.0", day=3)
        self.post("/deployments/dep-a/changes", "ops", {"day": 4, "criticality": 5})
        row, = self.get("/exposures")["exposures"]
        self.assertEqual((row["opened_day"], row["fix_by"], row["version"]), (2, 9, "1.1.0"))
        self.scan("2.0.0", day=5)
        self.assertEqual(self.get("/exposures")["exposures"], [])
        self.scan(day=6)
        row, = self.get("/exposures")["exposures"]
        self.assertEqual((row["opened_day"], row["fix_by"]), (6, 13))

    def test_c07_nonnegative_exact_days_and_successful_watermark(self):
        self.release()
        self.assert_error(self.post("/releases", "feed", {"day": -1, "package": "pkg", "version": "2.0.0"}), 422, "validation_failed")
        huge_day = 10 ** 60
        self.assert_error(self.post("/releases", "feed", {"day": huge_day, "package": "pkg", "version": "1.0.0"}), 409, "already_released")
        self.assertEqual(self.get("/summary")["day"], 0)
        self.release("2.0.0", day=huge_day)
        self.assert_error(self.post("/plans", "ops", {"day": huge_day - 1, "slots": 0}), 409, "stale_time")
        self.assertEqual(self.get("/summary")["day"], huge_day)

    def test_c09_version_grammar_and_numeric_order(self):
        for value in ["01.0.0", "1.0.0\n", "1.0", "1.0.0.0", "١.0.0", "1000000000.1.0", "1.0.0-rc", None]:
            with self.subTest(value=value):
                self.assert_error(self.post("/releases", "feed", {"day": 0, "package": "pkg", "version": value}), 422, "validation_failed")
        for value in ("1.9.0", "1.10.0", "999999999.0.0"):
            self.release(value)
        self.scan("1.9.0")
        self.publish(ranges=[{"introduced": "1.9.0", "fixed": "1.10.0"},
                             {"introduced": "999999999.0.0", "fixed": None}])
        self.assertEqual(self.post("/plans", "ops", {"day": 0, "slots": 1})[1]["plan"]["upgrades"][0]["version"], "1.10.0")

    def test_c10_c12_range_union_and_nullable_endpoints(self):
        for value in ("1.0.0", "2.0.0", "3.0.0"):
            self.release(value)
        self.publish(ranges=[{"introduced": "1.0.0", "fixed": "2.0.0"},
                             {"introduced": "1.0.0", "fixed": "3.0.0"}])
        for version, expected in (("1.0.0", 1), ("2.0.0", 1), ("3.0.0", 0)):
            self.scan(version)
            self.assertEqual(len(self.get("/exposures")["exposures"]), expected)
        base = {"day": 0, "advisory_id": "BAD", "package": "pkg", "likelihood": 0, "severity": 0}
        for bounds in ({"fixed": None}, {"introduced": None}, {"introduced": "2.0.0", "fixed": "2.0.0"}):
            self.assert_error(self.post("/advisories", "feed", dict(base, ranges=[bounds])), 422, "validation_failed")

    def test_c05_ascii_names_and_case_sensitive_identifiers(self):
        for value in ("A", "pkg_", "pkg\n", "-pkg", "é", "p" * 65):
            self.assert_error(self.post("/releases", "feed", {"day": 0, "package": value, "version": "1.0.0"}), 422, "validation_failed")
        self.release()
        self.scan()
        for identifier in ("z", "Z", "A-_.:"):
            self.publish(identifier)
        self.assertEqual([row["advisory_id"] for row in self.get("/exposures")["exposures"]], ["A-_.:", "Z", "z"])

    def test_c05_strict_json_and_nested_schema(self):
        for raw in (b"{", b"null", b"[]", b'{"day":0,"slots":0,"slots":0}', b'{"day":NaN,"slots":0}', b"\xff"):
            self.assert_error(self.request("POST", "/plans", "ops", key="json", raw=raw), 422, "validation_failed")
        for body in ({"day": True, "slots": 0}, {"day": 0, "slots": 1.0}, {"day": 0, "slots": None},
                     {"day": 0}, {"day": 0, "slots": 1, "extra": 0}):
            self.assert_error(self.post("/plans", "ops", body), 422, "validation_failed")
        self.assert_error(self.post("/deployments/dep-a/scans", "scanner", {"day": 0, "packages": [
            {"package": "pkg", "version": "1.0.0", "extra": True},
        ]}), 422, "validation_failed")

    def test_c04_error_precedence(self):
        path = "/deployments/missing/scans"
        for role, status, code in ((None, 401, "unauthenticated"), ("team-a", 403, "forbidden"), ("scanner", 404, "not_found")):
            self.assert_error(self.request("POST", path, role, raw=b"?"), status, code)
        self.release(day=18)
        path = "/deployments/dep-a/scans"
        old = {"day": 3, "packages": [{"package": "pkg", "version": "2.0.0"}]}
        self.assert_error(self.post(path, "scanner", old, "A"), 409, "stale_time")
        self.assert_error(self.post(path, "scanner", dict(old, packages=None), "A"), 422, "validation_failed")
        self.assert_error(self.post(path, "scanner", dict(old, day=2), "A"), 409, "idempotency_key_reuse")
        self.assert_error(self.post(path, "scanner", dict(old, day=18), "B"), 409, "unknown_release")

    def test_c06_reset_replaces_all_and_invalid_reset_is_atomic(self):
        self.post("/plans", "ops", {"day": 5, "slots": 0}, "R")
        invalid = initial_setup()
        invalid["deployments"][0]["windows"] = [0, 0]
        self.assert_error(self.request("POST", "/_test/reset", body=invalid), 422, "validation_failed")
        self.assertEqual(self.get("/summary")["day"], 5)
        invalid = initial_setup()
        invalid["teams"][0]["token"] = invalid["ops_token"]
        self.assert_error(self.request("POST", "/_test/reset", body=invalid), 422, "validation_failed")
        invalid = initial_setup()
        invalid["deployments"][0]["team_id"] = "missing"
        self.assert_error(self.request("POST", "/_test/reset", body=invalid), 422, "validation_failed")
        self.assertEqual(self.request("POST", "/_test/reset", body=initial_setup()), (204, None))
        self.assertEqual(self.get("/summary")["day"], 0)
        self.assertEqual(self.post("/plans", "ops", {"day": 0, "slots": 0}, "R")[0], 201)

    def test_c02_c03_role_matrix_and_team_scope(self):
        self.publish()
        for path in ("/summary", "/advisories/ADV", "/deployments/dep-a", "/exposures"):
            self.assert_error(self.request("GET", path), 401, "unauthenticated")
            self.assert_error(self.request("GET", path, "feed"), 403, "forbidden")
            self.assert_error(self.request("GET", path, "scanner"), 403, "forbidden")
        self.assert_error(self.request("GET", "/summary", "team-a"), 403, "forbidden")
        self.assert_error(self.request("GET", "/advisories/ADV", "team-a"), 403, "forbidden")
        self.assert_error(self.request("GET", "/deployments/dep-b", "team-a"), 404, "not_found")
        self.assertEqual(self.get("/deployments/dep-a", "team-a")["deployment"]["team_id"], "team-a")

    def test_c15_token_rotation(self):
        replacement = fixture_token("feed-renewed")
        self.assertEqual(self.post("/tokens", "ops", {"day": 4, "token": replacement, "role": "feed"}),
                         (200, {"token": {"day": 4, "role": "feed"}}))
        body = {"day": 4, "package": "pkg", "version": "1.0.0"}
        self.assert_error(self.post("/releases", "feed", body), 401, "unauthenticated")
        self.assertEqual(self.post("/releases", "feed-renewed", body)[0], 201)
        self.assert_error(self.post("/tokens", "ops", {"day": 4, "token": fixture_token("feed"), "role": "scanner"}), 409, "token_taken")
        self.assert_error(self.post("/tokens", "ops", {"day": 4, "token": "x", "team_id": "missing"}), 404, "not_found")
        self.assert_error(self.post("/tokens", "ops", {"day": 4, "token": "x", "role": "ops"}), 422, "validation_failed")
        self.assert_error(self.post("/tokens", "ops", {"day": 4, "token": "x", "role": "feed", "team_id": "team-a"}), 422, "validation_failed")
        self.assertEqual(self.post("/tokens", "ops", {"day": 4, "token": fixture_token("team-renewed"), "team_id": "team-a"}),
                         (200, {"token": {"day": 4, "team_id": "team-a"}}))

    def test_c10_c11_release_wire_shape_and_duplicates(self):
        self.release()
        self.assert_error(self.post("/releases", "feed", {"day": 0, "package": "pkg", "version": "1.0.0"}), 409, "already_released")

    def test_c12_advisory_wire_shape_and_validation(self):
        advisory = self.publish(severity=0)
        self.assertEqual(advisory, {"advisory_id": "ADV", "ecosystem": "plain", "package": "pkg", "ranges": [{"introduced": None, "fixed": "2.0.0"}],
                                    "severity": 0, "likelihood": 120, "published_day": 0, "exploited_day": None,
                                    "amended_day": None, "withdrawn_day": None})
        body = {"day": 0, "advisory_id": "ADV", "package": "pkg", "ranges": advisory["ranges"], "severity": 100, "likelihood": 1000}
        self.assert_error(self.post("/advisories", "feed", body), 409, "already_exists")
        for updates in ({"severity": True}, {"severity": 101}, {"likelihood": 1001}, {"ranges": []}, {"ranges": advisory["ranges"] * 11}):
            self.assert_error(self.post("/advisories", "feed", dict(body, **updates)), 422, "validation_failed")

    def test_c12_advisory_exploitation_and_read(self):
        self.publish(day=4)
        path = "/advisories/ADV/exploited"
        status, body = self.post(path, "feed", {"day": 5})
        self.assertEqual(status, 200)
        self.assertEqual(body, self.get("/advisories/ADV"))
        self.assertEqual(body["advisory"]["exploited_day"], 5)
        self.assert_error(self.post(path, "feed", {"day": 5}), 409, "already_exploited")
        self.assert_error(self.post("/advisories/missing/exploited", "feed", {"day": 5}), 404, "not_found")

    def test_c13_duplicate_unknown_and_empty_scan(self):
        self.release()
        self.scan()
        path = "/deployments/dep-a/scans"
        package = {"package": "pkg", "version": "1.0.0"}
        self.assert_error(self.post(path, "scanner", {"day": 2, "packages": [package, package]}), 422, "validation_failed")
        self.assert_error(self.post(path, "scanner", {"day": 2, "packages": [dict(package, version="2.0.0")]}), 409, "unknown_release")
        self.assertEqual(self.scan(None, day=3)["packages"], [])

    def test_c08_c14_deployment_wire_shape_and_package_order(self):
        self.assertEqual(self.get("/deployments/dep-a")["deployment"], {
            "deployment_id": "dep-a", "team_id": "team-a", "criticality": 3,
            "windows": [1, 0], "packages": [], "last_scan_day": None,
        })
        for package in ("z-pkg", "a-pkg"):
            self.release(package=package)
        packages = [{"package": package, "version": "1.0.0"} for package in ("z-pkg", "a-pkg")]
        status, body = self.post("/deployments/dep-a/scans", "scanner", {"day": 9, "packages": packages})
        self.assertEqual(status, 200)
        self.assertEqual(body, self.get("/deployments/dep-a", "team-a"))
        self.assertEqual(body["deployment"]["packages"], [dict(item, ecosystem="plain") for item in reversed(packages)])
        self.assertEqual(body["deployment"]["last_scan_day"], 9)

    def test_c14_c19_c25_deployment_changes_affect_weight_and_plan(self):
        self.release()
        self.release("2.0.0")
        self.scan()
        self.publish()
        path = "/deployments/dep-a/changes"
        for bad in ({"day": 1}, {"day": 1, "windows": []}, {"day": 1, "criticality": False}):
            self.assert_error(self.post(path, "ops", bad), 422, "validation_failed")
        self.assertEqual(self.post(path, "ops", {"day": 1, "windows": [2], "criticality": 4})[0], 200)
        self.assertEqual(self.get("/summary")["risk"], 360)
        self.assertEqual(self.get("/exposures")["exposures"][0]["fix_by"], 7)
        self.assertEqual(self.post("/plans", "ops", {"day": 1, "slots": 1})[1]["plan"]["upgrades"], [])
        self.assertEqual(len(self.post("/plans", "ops", {"day": 2, "slots": 1})[1]["plan"]["upgrades"]), 1)

    def test_c16_fix_by_thresholds_exact_shape_and_status(self):
        self.release()
        for severity in (0, 39, 40, 69, 70, 89, 90, 100):
            self.publish(str(severity), severity=severity)
        self.scan(day=1)
        self.post("/advisories/90/exploited", "feed", {"day": 8})
        items = {int(row["advisory_id"]): row for row in self.get("/exposures")["exposures"]}
        self.assertEqual([items[s]["fix_by"] for s in (0, 39, 40, 69, 70, 89, 90, 100)], [181, 181, 91, 91, 31, 31, 8, 8])
        self.assertEqual(items[90], {"deployment_id": "dep-a", "advisory_id": "90", "ecosystem": "plain", "package": "pkg", "version": "1.0.0",
                                     "opened_day": 1, "fix_by": 8, "exploited": True, "overdue": False,
                                     "accepted_until": None, "via": ["pkg"]})
        self.post("/plans", "ops", {"day": 9, "slots": 0})
        self.assertTrue(next(row for row in self.get("/exposures")["exposures"] if row["advisory_id"] == "90")["overdue"])

    def test_c03_c18_pagination_filter_and_tenant_scope(self):
        self.release()
        self.scan()
        self.scan(deployment="dep-b")
        for index in range(101):
            self.publish(f"A{index:03}")
        first = self.get("/exposures")
        self.assertTrue(first["has_more"])
        self.assertEqual(len(first["exposures"]), 100)
        self.assertEqual(first["exposures"][-1]["advisory_id"], "A099")
        second = self.get("/exposures?limit=500&after=dep-a%2FA099")
        self.assertFalse(second["has_more"])
        self.assertEqual(len(second["exposures"]), 102)
        self.assertEqual(second["exposures"][0]["advisory_id"], "A100")
        self.assertEqual(second["exposures"][1]["deployment_id"], "dep-b")
        team = self.get("/exposures?limit=500", "team-a")
        self.assertEqual({row["deployment_id"] for row in team["exposures"]}, {"dep-a"})
        self.assert_error(self.request("GET", "/exposures?deployment_id=dep-b&limit=0", "team-a"), 404, "not_found")
        for query in ("limit=0", "limit=501", "limit=1.0", "after=dep-a/A/B", "after=dep-a/", "after=dep-a/%FF", "after="):
            self.assert_error(self.request("GET", f"/exposures?{query}", "ops"), 422, "validation_failed")

    def test_c25_plan_per_day_and_slot_limits(self):
        body = {"day": 0, "slots": 1000}
        self.assertEqual(self.post("/plans", "ops", body), (201, {"plan": dict(body, upgrades=[])}))
        self.assert_error(self.post("/plans", "ops", body), 409, "already_planned")
        self.assert_error(self.post("/plans", "ops", dict(body, slots=1001)), 422, "validation_failed")
        self.assert_error(self.post("/plans", "ops", dict(body, slots=-1)), 422, "validation_failed")

    def test_c19_summary_sums_exact_risk(self):
        self.release()
        self.publish("severe", severity=90)
        self.publish("medium", severity=70)
        self.scan()
        self.scan(deployment="dep-b")
        self.post("/advisories/severe/exploited", "feed", {"day": 8})
        self.assertEqual(self.get("/summary"), {"day": 8, "open_exposures": 4, "overdue": 2,
                                                "exploited_open": 2, "risk": (3 + 5) * (90 * 10 * 5 + 70)})

    def test_c28_all_mutations_require_key_and_scope_by_role(self):
        self.publish()
        for path, role, body in (
            ("/releases", "feed", {"day": 0, "package": "pkg", "version": "1.0.0"}),
            ("/advisories", "feed", {"day": 0, "advisory_id": "B", "package": "pkg", "ranges": [{"introduced": None, "fixed": None}],
                                    "severity": 0, "likelihood": 0}),
            ("/advisories/ADV/exploited", "feed", {"day": 0}),
            ("/deployments/dep-a/scans", "scanner", {"day": 0, "packages": []}),
            ("/deployments/dep-a/changes", "ops", {"day": 0, "criticality": 2}),
            ("/tokens", "ops", {"day": 0, "role": "feed", "token": "new"}),
            ("/plans", "ops", {"day": 0, "slots": 0}),
        ):
            for key in (None, "", "x" * 201):
                self.assert_error(self.request("POST", path, role, body, key=key), 422, "validation_failed")
        key = "x" * 200
        self.assertEqual(self.post("/plans", "ops", {"day": 0, "slots": 0}, key)[0], 201)
        self.assertEqual(self.post("/advisories/ADV/exploited", "feed", {"day": 0}, key)[0], 200)

    def test_c15_c28_c29_replay_refusals_rotation_and_restart(self):
        bad_scan = {"day": 1, "packages": [{"package": "pkg", "version": "1.0.0"}]}
        path = "/deployments/dep-a/scans"
        refused = self.post(path, "scanner", bad_scan, "scan")
        self.assert_error(refused, 409, "unknown_release")
        self.release(day=16)
        stale = self.post(path, "scanner", bad_scan, "stale")
        self.assert_error(stale, 409, "stale_time")
        self.post("/tokens", "ops", {"day": 17, "role": "scanner", "token": fixture_token("scanner-new")})
        self.service.close()
        self.service = Service(self.path)
        self.assertEqual(self.post(path, "scanner-new", dict(reversed(list(bad_scan.items()))), "scan"), refused)
        self.assertEqual(self.post(path, "scanner-new", bad_scan, "stale"), stale)
        self.assert_error(self.post("/deployments/dep-b/scans", "scanner-new", bad_scan, "scan"), 409, "idempotency_key_reuse")

    def test_c30_state_transfer_to_another_instance(self):
        self.release()
        self.release("2.0.0")
        self.scan()
        self.publish()
        plan_request = {"day": 7, "slots": 5}
        planned = self.post("/plans", "ops", plan_request, "plan")
        self.assertTrue(planned[1]["plan"]["upgrades"])
        self.post("/tokens", "ops", {"day": 7, "role": "feed", "token": fixture_token("new-feed")})
        refused_body = {"day": 7, "package": "pkg", "version": "1.0.0"}
        refused = self.post("/releases", "new-feed", refused_body, "refusal")
        snapshot = self.get("/_test/export", role=None)
        summary = self.get("/summary")
        exposure = self.get("/exposures")
        self.service.close()
        self.service = Service(self.path.with_name("destination.sqlite3"))
        self.assertEqual(self.request("POST", "/_test/import", body=json.loads(snapshot)), (204, None))
        self.assertEqual(self.get("/_test/export", role=None), snapshot)
        self.assertEqual(self.get("/summary"), summary)
        self.assertEqual(self.get("/exposures"), exposure)
        self.assertEqual(self.post("/plans", "ops", plan_request, "plan"), planned)
        self.assertEqual(self.post("/releases", "new-feed", refused_body, "refusal"), refused)
        self.assert_error(self.post("/tokens", "ops", {"day": 7, "role": "feed", "token": fixture_token("feed")}), 409, "token_taken")
        invalid = json.loads(snapshot)
        invalid["payload"]["events"].pop()
        invalid_response = json.loads(snapshot)
        invalid_response["payload"]["events"][-1][-1] = {"release": refused_body}
        invalid_response["checksum"] = hashlib.sha256(canonical(invalid_response["payload"]).encode()).hexdigest()
        for candidate in (invalid, invalid_response, {}, {"payload": []}):
            self.assert_error(self.request("POST", "/_test/import", body=candidate), 422, "validation_failed")
        self.assertEqual(self.get("/summary"), summary)

    def test_c19_c35_loss_after_carrying_out_an_irreversible_patch(self):
        self.release()
        self.release("2.0.0")
        self.scan()
        self.publish(severity=90)
        loss = 0
        for day in range(8):
            status, response = self.post("/plans", "ops", {"day": day, "slots": int(day > 0)})
            self.assertEqual(status, 201)
            for upgrade in response["plan"]["upgrades"]:
                self.scan(upgrade["version"], deployment=upgrade["deployment_id"], day=day)
            loss += self.get("/summary")["risk"]
        self.assertEqual(loss, 270)

    def test_c08_c09_c10_c12_c13_c18_ecosystem_aliases_and_original_spelling(self):
        plain = {"package": "pkg", "version": "1.0.0"}
        heron = {"ecosystem": "heron", "package": "pkg", "version": "1.0"}
        for release in (plain, heron):
            self.assertEqual(self.post("/releases", "feed", dict(release, day=0))[0], 201)
        self.assert_error(self.post("/releases", "feed", dict(heron, day=0, version="0!1")), 409, "already_released")
        self.assert_error(self.post("/releases", "feed", dict(plain, day=0, ecosystem=None)), 422, "validation_failed")
        bounds = [{"introduced": "0!1.0.0", "fixed": "2.0.0.0"}]
        advisory = {"ecosystem": "heron", "advisory_id": "H", "package": "pkg", "day": 0,
                    "ranges": bounds, "severity": 90, "likelihood": 0}
        status, response = self.post("/advisories", "feed", advisory)
        self.assertEqual(status, 201)
        self.assertEqual(response["advisory"]["ranges"], bounds)
        self.publish("P")
        scan = {"day": 1, "packages": [plain, dict(heron, version="1.0.0.0")]}
        status, response = self.post("/deployments/dep-a/scans", "scanner", scan)
        self.assertEqual(status, 200)
        self.assertEqual(response["deployment"]["packages"], [scan["packages"][1], dict(plain, ecosystem="plain")])
        row, = self.get("/exposures?ecosystem=heron&limit=1")["exposures"]
        self.assertEqual((row["ecosystem"], row["advisory_id"], row["version"]), ("heron", "H", "1.0.0.0"))
        self.assertFalse(self.get("/exposures?ecosystem=heron&limit=1")["has_more"])
        self.assert_error(self.request("GET", "/exposures?ecosystem=", "ops"), 422, "validation_failed")
        self.assert_error(self.post("/deployments/dep-a/scans", "scanner", {
            "day": 2, "packages": [heron, dict(heron, version="0!1")],
        }), 422, "validation_failed")
        self.post("/deployments/dep-a/scans", "scanner", {"day": 2, "packages": [heron, plain]})
        row, = self.get("/exposures?ecosystem=heron")["exposures"]
        self.assertEqual((row["opened_day"], row["fix_by"], row["version"]), (1, 8, "1.0"))

    def test_c23_c25_shared_slots_and_yanked_target_filter(self):
        base = {"ecosystem": "wren", "package": "pkg", "day": 0}
        for version in ("1.0.0+release", "2.0.0", "3.0.0+release"):
            self.assertEqual(self.post("/releases", "feed", dict(base, version=version))[0], 201)
        self.assertEqual(self.post("/advisories", "feed", dict(
            base, advisory_id="W", severity=90, likelihood=80, ranges=[{"introduced": None, "fixed": "2.0.0"}],
        ))[0], 201)
        for deployment in ("dep-a", "dep-b"):
            self.assertEqual(self.post(f"/deployments/{deployment}/scans", "scanner", {
                "day": 0, "packages": [{"ecosystem": "wren", "package": "pkg", "version": "1.0.0+scan"}],
            })[0], 200)
        yank = dict(base, version="3.0.0+alias")
        self.assertEqual(self.post("/yanks", "feed", yank, "yank"),
                         (200, {"yank": dict(yank, version="3.0.0+release")}))
        self.assert_error(self.post("/yanks", "feed", yank), 409, "already_yanked")
        self.assert_error(self.post("/yanks", "feed", dict(yank, version="5.0.0")), 409, "unknown_release")
        status, plan = self.post("/plans", "ops", {"day": 0, "slots": 1})
        self.assertEqual(status, 201)
        self.assertEqual({(u["deployment_id"], u["ecosystem"], u["version"]) for u in plan["plan"]["upgrades"]},
                         {("dep-a", "wren", "2.0.0"), ("dep-b", "wren", "2.0.0")})
        self.assertEqual(self.post("/deployments/dep-a/scans", "scanner", {
            "day": 1, "packages": [{"ecosystem": "wren", "package": "pkg", "version": "3.0.0+scan"}],
        })[0], 200)
        snapshot = self.get("/_test/export", role=None)
        self.assertEqual(self.request("POST", "/_test/import", raw=snapshot), (204, None))
        self.assertEqual(self.post("/yanks", "feed", yank, "yank")[1]["yank"]["version"], "3.0.0+release")
        self.assert_error(self.post("/yanks", "feed", dict(yank, day=1)), 409, "already_yanked")

    def test_c03_c04_c24_c28_freeze_scope_overlap_and_rotation(self):
        self.release()
        self.release("2.0.0")
        self.publish()
        self.scan()
        body = {"day": 0, "deployment_id": "dep-a", "from": 0, "until": 1}
        foreign = dict(body, deployment_id="dep-b")
        self.assert_error(self.post("/freezes", "team-a", dict(foreign, until=True)), 422, "validation_failed")
        refused = self.post("/freezes", "team-a", foreign, "shared")
        self.assert_error(refused, 404, "not_found")
        self.assertEqual(self.post("/freezes", "team-b", foreign, "shared"), (201, {"freeze": foreign}))
        self.assertEqual(self.post("/freezes", "team-a", body, "own"), (201, {"freeze": body}))
        self.assertEqual(self.post("/freezes", "ops", dict(body, **{"from": 1, "until": 7}))[0], 201)
        self.assertEqual(self.post("/tokens", "ops", {
            "day": 1, "team_id": "team-a", "token": fixture_token("team-rotated"),
        })[0], 200)
        self.service.close()
        self.service = Service(self.path)
        self.assertEqual(self.post("/freezes", "team-rotated", foreign, "shared"), refused)
        self.assert_error(self.post("/freezes", "team-rotated", dict(foreign, day=1, **{"from": 1}), "shared"),
                          409, "idempotency_key_reuse")
        for day in (1, 7):
            self.assertEqual(self.post("/plans", "ops", {"day": day, "slots": 1})[1]["plan"]["upgrades"], [])
        self.assertEqual(len(self.post("/plans", "ops", {"day": 8, "slots": 1})[1]["plan"]["upgrades"]), 1)

    def test_c31_imports_actual_stage_one_export_and_keeps_retry_bodies(self):
        legacy = Path(__file__).resolve().parents[2] / "stage-1"
        legacy_writer = """
import json, sys
from exposure.service import Service

service = Service(":memory:")
try:
    for method, path, auth, key, body in json.load(sys.stdin):
        status, _ = service.handle(method, path, authorization=auth, key=key, raw=json.dumps(body).encode())
        assert status in (200, 201, 204, 409)
    sys.stdout.buffer.write(service.handle("GET", "/_test/export")[1])
finally:
    service.close()
"""
        release = {"day": 0, "package": "pkg", "version": "1.0.0"}
        scan = {"day": 0, "packages": [{"package": "pkg", "version": "1.0.0"}]}
        plan = {"day": 7, "slots": 1}
        requests = [
            ("POST", "/_test/reset", None, None, initial_setup()),
            ("POST", "/releases", credential("feed"), "release", release),
            ("POST", "/releases", credential("feed"), "duplicate", release),
            ("POST", "/releases", credential("feed"), "patched", dict(release, version="2.0.0")),
            ("POST", "/deployments/dep-a/scans", credential("scanner"), "scan", scan),
            ("POST", "/advisories", credential("feed"), "advisory", {
                "day": 0, "package": "pkg", "advisory_id": "old", "severity": 90,
                "likelihood": 0, "ranges": [{"introduced": None, "fixed": "2.0.0"}],
            }),
            ("POST", "/plans", credential("ops"), "plan", plan),
            ("POST", "/tokens", credential("ops"), "rotate", {
                "day": 8, "role": "feed", "token": fixture_token("new-feed"),
            }),
        ]
        process = subprocess.run(
            [sys.executable, "-B", "-c", legacy_writer], cwd=legacy,
            input=json.dumps(requests).encode(), capture_output=True, check=True, timeout=10,
        )
        self.assertEqual(self.request("POST", "/_test/import", raw=process.stdout), (204, None))
        self.assertEqual(self.get("/summary")["day"], 8)
        self.assertEqual(self.get("/summary?as_of=0")["open_exposures"], 1)
        self.assertEqual(self.get("/deployments/dep-a?as_of=0")["deployment"]["last_scan_day"], 0)
        day_zero = self.get("/exposures?as_of=0")
        self.assertEqual(day_zero["exposures"][0]["version"], "1.0.0")
        self.assertEqual(self.get("/exposures")["exposures"][0]["ecosystem"], "plain")
        entries = {entry[1]: (entry[-2], entry[-1]) for entry in json.loads(process.stdout)["payload"]["events"]}
        for path, role, key, body in (
            ("/releases", "new-feed", "release", release),
            ("/releases", "new-feed", "duplicate", release),
            ("/deployments/dep-a/scans", "scanner", "scan", scan),
            ("/plans", "ops", "plan", plan),
        ):
            self.assertEqual(self.post(path, role, body, key), entries[key])
        self.assert_error(self.post("/releases", "feed", release, "release"), 401, "unauthenticated")
        self.assertEqual(self.post("/releases", "new-feed", dict(release, day=9, version="3.0.0"))[0], 201)
        upgraded = self.get("/_test/export", role=None)
        self.assertEqual(self.request("POST", "/_test/import", raw=upgraded), (204, None))
        self.assertEqual(self.post("/plans", "ops", plan, "plan"), entries["plan"])
        self.assertEqual(self.get("/summary")["day"], 9)
        self.assertEqual(self.get("/exposures?as_of=0"), day_zero)


if __name__ == "__main__":
    unittest.main()
