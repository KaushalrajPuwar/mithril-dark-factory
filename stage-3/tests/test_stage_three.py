import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from exposure.service import Service
from test_contract import ContractFixture, credential, fixture_token, initial_setup


def requires(package, introduced=None, fixed=None):
    return {"package": package, "range": {"introduced": introduced, "fixed": fixed}}


class StageThreeTests(ContractFixture):
    def add_release(self, name, version, *requirements, ecosystem="wren", day=0):
        body = {"day": day, "ecosystem": ecosystem, "package": name, "version": version}
        if requirements:
            body["requires"] = list(requirements)
        response = self.post("/releases", "feed", body)
        self.assertEqual(response, (201, {"release": dict(body, requires=list(requirements))}))

    def install(self, day, packages, deployment="dep-a", ecosystem="wren"):
        status, result = self.post(f"/deployments/{deployment}/scans", "scanner", {
            "day": day,
            "packages": [{"ecosystem": ecosystem, "package": name, "version": version} for name, version in packages],
        })
        self.assertEqual(status, 200, result)
        return result["deployment"]

    def disclose(self, package, identifier="ADV", day=0, ecosystem="wren", fixed="2.0.0"):
        status, result = self.post("/advisories", "feed", {
            "day": day, "ecosystem": ecosystem, "package": package, "advisory_id": identifier,
            "severity": 90, "likelihood": 0, "ranges": [{"introduced": None, "fixed": fixed}],
        })
        self.assertEqual(status, 201, result)

    def plan(self, day, slots):
        status, result = self.post("/plans", "ops", {"day": day, "slots": slots})
        self.assertEqual(status, 201, result)
        return {(row["deployment_id"], row["package"]): row["version"] for row in result["plan"]["upgrades"]}

    def test_c05_c11_requires_validates_nested_shapes_and_ranges(self):
        baseline = {"day": 0, "ecosystem": "heron", "package": "app", "version": "1"}
        declaration = requires("lib", "1!1rc0", "1!1")
        invalid = (
            None, {}, [None], [requires("app")], [requires("lib"), requires("lib")],
            [requires(f"lib-{index}") for index in range(11)], [dict(declaration, ecosystem="heron")],
            [{"package": "lib", "range": {"fixed": None}}], [requires("lib", "1", "1.0")],
            [requires("lib", True)], [requires("lib", "1.0.0+other")],
        )
        for value in invalid:
            with self.subTest(value=value):
                self.assert_error(self.post("/releases", "feed", dict(baseline, requires=value)), 422, "validation_failed")
        self.add_release("app", "1", declaration, ecosystem="heron")
        self.add_release("beta", "1", *[requires(f"lib-{index}") for index in range(10)], ecosystem="heron")
        self.assert_error(self.post("/yanks", "feed", dict(baseline, requires=[])), 422, "validation_failed")

    def test_c17_provenance_tracks_cycles_aliases_and_unsatisfied_ranges(self):
        self.add_release("a", "1.0.0+published", requires("b", introduced="2.0.0"))
        self.add_release("b", "1.0.0", requires("a"))
        self.add_release("z-root", "1.0.0", requires("a"), requires("b"))
        self.add_release("a-root", "1.0.0", requires("b"))
        self.disclose("a", "A")
        self.disclose("b", "B")
        cycle = [("a", "1.0.0+scanned"), ("b", "1.0.0")]
        self.install(1, cycle)
        self.assertEqual([row["via"] for row in self.get("/exposures")["exposures"]], [[], []])
        self.install(2, [*cycle, ("z-root", "1.0.0"), ("a-root", "1.0.0")])
        self.assertEqual([row["via"] for row in self.get("/exposures")["exposures"]],
                         [["a-root", "z-root"], ["a-root", "z-root"]])
        self.assertEqual([row["via"] for row in self.get("/exposures?as_of=1")["exposures"]], [[], []])
        self.install(3, [cycle[0]])
        row, = self.get("/exposures")["exposures"]
        self.assertEqual((row["version"], row["via"], row["opened_day"]), ("1.0.0+scanned", ["a"], 1))

    def test_c03_c04_c18_c20_historical_filters_and_validation_order(self):
        self.add_release("lib", "1.0.0")
        self.disclose("lib", "A")
        self.disclose("lib", "B")
        for deployment in ("dep-a", "dep-b"):
            self.install(1, [("lib", "1.0.0")], deployment)
        self.install(2, [], "dep-a")
        page = self.get("/exposures?ecosystem=wren&as_of=1&limit=1&after=dep-a/A", "team-a")
        self.assertEqual([row["advisory_id"] for row in page["exposures"]], ["B"])
        self.assertFalse(page["has_more"])
        self.assert_error(self.request("GET", "/exposures?as_of=bad&deployment_id=dep-b", "team-a"), 404, "not_found")
        self.assert_error(self.request("GET", "/deployments/dep-b?as_of=bad", "team-a"), 404, "not_found")
        with patch("exposure.contract.historical_day") as validate:
            for query in ("limit=0", "after=u/v/w"):
                self.assert_error(self.request("GET", f"/exposures?{query}&as_of=bad", "ops"), 422, "validation_failed")
            validate.assert_not_called()
        for path in ("/exposures", "/summary", "/deployments/dep-a"):
            for value in ("", "3", "-1", "1.5", "true", "1&as_of=1", "%FF"):
                self.assert_error(self.request("GET", f"{path}?as_of={value}", "ops"), 422, "validation_failed")
        self.assertEqual(self.get("/summary?as_of=0001")["open_exposures"], 4)

    def test_c16_c19_c21_c22_c30_end_of_day_history_survives_export_restart(self):
        self.add_release("lib", "1.0.0")
        self.add_release("lib", "2.0.0")
        self.add_release("app", "1.0.0", requires("lib"))
        self.install(1, [("lib", "1.0.0+old"), ("app", "1.0.0")])
        self.disclose("lib", day=2)
        self.install(3, [("lib", "1.0.0+new")])
        self.install(4, [("lib", "2.0.0")])
        self.install(4, [("lib", "1.0.0")])
        self.post("/deployments/dep-a/changes", "ops", {"day": 4, "criticality": 5, "windows": [4]})
        self.post("/advisories/ADV/exploited", "feed", {"day": 11})
        self.plan(12, 0)

        self.assertIsNone(self.get("/deployments/dep-a?as_of=0")["deployment"]["last_scan_day"])
        self.assertEqual(self.get("/summary?as_of=1")["open_exposures"], 0)
        day2, = self.get("/exposures?as_of=2")["exposures"]
        self.assertEqual((day2["version"], day2["via"], day2["fix_by"]), ("1.0.0+old", ["app"], 9))
        day3, = self.get("/exposures?as_of=3")["exposures"]
        self.assertEqual((day3["version"], day3["via"], day3["fix_by"]), ("1.0.0+new", ["lib"], 9))
        day4, = self.get("/exposures?as_of=4")["exposures"]
        self.assertEqual((day4["opened_day"], day4["fix_by"], day4["exploited"]), (4, 11, False))
        self.assertEqual(self.get("/summary?as_of=3")["risk"], 270)
        self.assertEqual(self.get("/summary?as_of=10")["risk"], 450)
        self.assertEqual(self.get("/summary?as_of=11")["risk"], 4500)
        self.assertEqual(self.get("/summary?as_of=12")["risk"], 22500)
        read_paths = [f"{path}?as_of={day}" for path in ("/exposures", "/summary", "/deployments/dep-a")
                      for day in (0, 2, 3, 4, 10, 11, 12)]
        before = {path: self.get(path) for path in read_paths}
        self.assertEqual(before["/deployments/dep-a?as_of=4"]["deployment"]["windows"], [4])
        self.assertEqual(before["/deployments/dep-a?as_of=3"]["deployment"]["last_scan_day"], 3)
        export = self.get("/_test/export", role=None)
        self.service.close()
        self.service = Service(self.path.with_name("restored.sqlite3"))
        self.assertEqual(self.request("POST", "/_test/import", raw=export), (204, None))
        self.assertEqual({path: self.get(path) for path in read_paths}, before)
        self.service.close()
        self.service = Service(self.path.with_name("restored.sqlite3"))
        self.assertEqual({path: self.get(path) for path in read_paths}, before)

    def test_c25_c26_c27_bundle_requires_both_clients_and_respects_remaining_slots(self):
        self.add_release("lib", "1.0.0")
        self.add_release("lib", "2.0.0")
        self.add_release("lib", "3.0.0")
        for name in ("api", "worker"):
            self.add_release(name, "1.0.0", requires("lib", fixed="2.0.0"))
        self.add_release("api", "2.0.0", requires("lib", introduced="2.0.0"))
        self.add_release("worker", "2.0.0", requires("lib", "2.0.0", "3.0.0"))
        self.add_release("irrelevant", "1.0.0", requires("missing"))
        self.disclose("lib")
        packages = [(name, "1.0.0") for name in ("lib", "worker", "api", "irrelevant")]
        before = self.install(0, packages)
        self.assertEqual(self.plan(0, 2), {})
        self.assertEqual(self.plan(1, 3), {
            ("dep-a", "api"): "2.0.0", ("dep-a", "lib"): "2.0.0", ("dep-a", "worker"): "2.0.0",
        })
        self.assertEqual(self.get("/deployments/dep-a")["deployment"], before)

    def test_c26_c27_cycle_missing_targets_alternatives_and_shared_cost(self):
        self.add_release("app", "1.0.0", requires("lib", fixed="2.0.0"))
        self.add_release("app", "2.0.0", requires("missing"))
        self.add_release("app", "3.0.0", requires("lib", introduced="2.0.0"))
        self.add_release("lib", "1.0.0")
        self.add_release("lib", "2.0.0", requires("app", introduced="3.0.0"))
        self.disclose("lib")
        for deployment in ("dep-a", "dep-b"):
            self.install(0, [("app", "1.0.0"), ("lib", "1.0.0")], deployment)
        self.assertEqual(self.plan(0, 3), {
            (deployment, name): version
            for deployment in ("dep-a", "dep-b")
            for name, version in (("app", "3.0.0"), ("lib", "2.0.0"))
        })

    def test_c31_stage_two_export_and_database_boundary(self):
        legacy = Path(__file__).resolve().parents[2] / "stage-2"
        body = {"day": 2, "ecosystem": "wren", "package": "lib", "version": "1.0.0+published"}
        old_path = self.path.with_name("stage-two.sqlite3")
        requests = [
            ("POST", "/_test/reset", None, None, initial_setup()),
            ("POST", "/releases", credential("feed"), "released", body),
            ("POST", "/deployments/dep-a/scans", credential("scanner"), "scan", {
                "day": 2, "packages": [{"ecosystem": "wren", "package": "lib", "version": "1.0.0+scanned"}],
            }),
            ("POST", "/advisories", credential("feed"), "adv", {
                "day": 3, "ecosystem": "wren", "package": "lib", "advisory_id": "ADV",
                "severity": 90, "likelihood": 0, "ranges": [{"introduced": None, "fixed": None}],
            }),
            ("POST", "/tokens", credential("ops"), "rotate", {
                "day": 4, "role": "feed", "token": fixture_token("feed-new"),
            }),
            ("POST", "/releases", credential("feed-new"), "stale", body),
        ]
        code = """
import json, sys
from exposure.service import Service
service = Service(sys.argv[1])
for method, path, auth, key, body in json.load(sys.stdin):
    status, _ = service.handle(method, path, authorization=auth, key=key, raw=json.dumps(body).encode())
    assert status in (200, 201, 204, 409)
sys.stdout.buffer.write(service.handle("GET", "/_test/export")[1])
service.close()
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", code, str(old_path)], cwd=legacy,
            input=json.dumps(requests).encode(), capture_output=True, check=True, timeout=10,
        )
        self.assertEqual(self.request("POST", "/_test/import", raw=result.stdout), (204, None))
        for mode in ("import", "open original database"):
            with self.subTest(mode=mode):
                if mode == "open original database":
                    self.service.close()
                    self.service = Service(old_path)
                self.assert_error(self.request("GET", "/summary?as_of=3", "ops"), 422, "validation_failed")
                row, = self.get("/exposures?as_of=4")["exposures"]
                self.assertEqual((row["ecosystem"], row["version"], row["via"]), ("wren", "1.0.0+scanned", ["lib"]))
                self.assertEqual(self.post("/releases", "feed-new", body, "released"), (201, {"release": body}))
                self.assert_error(self.post("/releases", "feed-new", body, "stale"), 409, "stale_time")
                status, release = self.post("/releases", "feed-new", dict(body, day=5, version="2.0.0"))
                self.assertEqual((status, release["release"]["requires"]), (201, []))
                export = self.get("/_test/export", role=None)
                self.assertEqual(self.request("POST", "/_test/import", raw=export), (204, None))
                self.assertEqual(self.get("/summary?as_of=4")["day"], 4)
                self.assert_error(self.request("GET", "/summary?as_of=3", "ops"), 422, "validation_failed")
