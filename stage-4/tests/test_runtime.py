import concurrent.futures
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_contract import credential, fixture_token, initial_setup
from exposure.service import Service


STAGE = Path(__file__).resolve().parents[1]


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name, "state.sqlite3")
        self.process = None
        self.addCleanup(self.stop)
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            self.port = reserved.getsockname()[1]

    def start(self):
        env = dict(os.environ, PORT=str(self.port), EXPOSURE_DB=str(self.database), PYTHONDONTWRITEBYTECODE="1")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "exposure.http"], cwd=STAGE, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.fail(self.process.stderr.read().decode())
            try:
                if self.request("GET", "/health")[0] == 200:
                    return
            except OSError:
                time.sleep(0.01)
        self.fail("The HTTP server never became healthy")

    def stop(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=5)
        self.process.stderr.close()
        self.process = None

    def request(self, method, path, role=None, body=None, key=None):
        headers = {}
        if role is not None:
            headers["Authorization"] = credential(role)
        if key is not None:
            headers["Idempotency-Key"] = key
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            connection.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
        finally:
            connection.close()

    def test_c01_c02_runtime_port_health_and_chunked_json(self):
        self.start()
        self.assertEqual(self.request("GET", "/health"), (200, {"status": "ok"}))
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            body = json.dumps(initial_setup()).encode()
            connection.request("POST", "/_test/reset", (body[:30], body[30:]), encode_chunked=True)
            response = connection.getresponse()
            self.assertEqual(response.status, 204)
            self.assertEqual(response.read(), b"")
            connection.request("GET", "/summary", headers={"Authorization": credential("ops")})
            summary = connection.getresponse()
            self.assertEqual(summary.status, 200)
            self.assertEqual(json.loads(summary.read())["day"], 0)
        finally:
            connection.close()

    def test_c28_c34_fifty_parallel_http_requests_serialize_duplicate_release(self):
        self.start()
        self.assertEqual(self.request("POST", "/_test/reset", body=initial_setup()), (204, None))
        body = {"day": 0, "package": "pkg", "version": "1.0.0"}

        def release(index):
            return self.request("POST", "/releases", "feed", body, key=f"parallel-{index}")

        with concurrent.futures.ThreadPoolExecutor(max_workers=50) as pool:
            results = list(pool.map(release, range(50)))
        self.assertEqual([status for status, _ in results].count(201), 1)
        self.assertEqual([status for status, _ in results].count(409), 49)
        for index, result in enumerate(results):
            self.assertEqual(release(index), result)
        new_body = dict(body, version="2.0.0")

        def retry(_index):
            return self.request("POST", "/releases", "feed", new_body, key="shared")

        with concurrent.futures.ThreadPoolExecutor(max_workers=50) as pool:
            retries = list(pool.map(retry, range(50)))
        self.assertEqual(retries, [(201, {"release": dict(new_body, ecosystem="plain", requires=[])})] * 50)

    def test_c34_fleet_data_limits(self):
        service = Service(self.database)
        self.addCleanup(service.close)
        keys = iter(range(100_000))

        def request(method, target, role=None, body=None):
            return service.handle(method, target, authorization=credential(role) if role else None,
                                  key=str(next(keys)), raw=json.dumps(body).encode())

        roles = {f"{role}_token": fixture_token(role) for role in ("ops", "feed", "scanner")}
        team_ids = [f"team-{index:02}" for index in range(20)]
        teams = [{"team_id": identifier, "token": fixture_token(identifier)} for identifier in team_ids]
        deployments = [{"deployment_id": f"dep-{index:03}", "team_id": team_ids[index % 20],
                        "criticality": 5, "windows": [0]} for index in range(300)]
        self.assertEqual(request("POST", "/_test/reset", body=dict(roles, teams=teams, deployments=deployments))[0], 204)
        packages = [f"package-{index:03}" for index in range(100)]
        for package in packages:
            for index in range(30):
                body = {"day": 0, "package": package, "version": f"1.{index}.0"}
                self.assertEqual(request("POST", "/releases", "feed", body)[0], 201)
        for index in range(600):
            body = {"day": 0, "advisory_id": f"ADV-{index:03}", "package": packages[0], "severity": 75,
                    "likelihood": 100, "ranges": [{"introduced": None, "fixed": "1.1.0"}]}
            self.assertEqual(request("POST", "/advisories", "feed", body)[0], 201)
        installed = [{"package": package, "version": "1.0.0"} for package in packages[:30]]
        for deployment in deployments:
            self.assertEqual(request("POST", f"/deployments/{deployment['deployment_id']}/scans", "scanner",
                                     {"day": 0, "packages": installed})[0], 200)
        self.assertEqual(request("GET", "/summary", "ops")[1]["open_exposures"], 180_000)
        status, result = request("POST", "/plans", "ops", {"day": 175, "slots": 1000})
        self.assertEqual(status, 201)
        self.assertEqual(len(result["plan"]["upgrades"]), 300)

    def test_c28_c29_abrupt_restart_keeps_acknowledged_state_and_response_history(self):
        self.start()
        self.assertEqual(self.request("POST", "/_test/reset", body=initial_setup()), (204, None))
        body = {"day": 7, "package": "pkg", "version": "1.0.0"}
        accepted = self.request("POST", "/releases", "feed", body, "accepted")
        refused = self.request("POST", "/releases", "feed", body, "refused")
        self.assertEqual((accepted[0], refused[0]), (201, 409))
        self.assertEqual(self.request("POST", "/tokens", "ops", {
            "day": 9, "role": "feed", "token": fixture_token("feed-rotated"),
        }, "rotate")[0], 200)
        scan = {"day": 9, "packages": [{"package": "pkg", "version": "1.0.0"}]}
        self.assertEqual(self.request("POST", "/deployments/dep-a/scans", "scanner", scan, "scan")[0], 200)
        self.assertEqual(self.request("POST", "/advisories", "feed-rotated", {
            "day": 10, "package": "pkg", "advisory_id": "ADV", "severity": 90, "likelihood": 0,
            "ranges": [{"introduced": None, "fixed": None}],
        }, "advisory")[0], 201)
        flag = self.request("POST", "/advisories/ADV/exploited", "feed-rotated", {"day": 11, "since": 10}, "flag")
        self.assertEqual(flag[0], 200)
        acceptance = {"day": 11, "until": 22, "deployment_id": "dep-a", "advisory_id": "ADV"}
        accepted_risk = self.request("POST", "/acceptances", "team-a", acceptance, "risk")
        self.assertEqual(accepted_risk[0], 201)
        late = {"day": 10, "packages": []}
        late_response = self.request("POST", "/deployments/dep-a/scans", "scanner", late, "late")
        self.assertEqual(late_response[0], 200)
        known = self.request("GET", "/summary?as_of=10&known=10", "ops")
        self.assertEqual(known, (200, {"day": 10, "open_exposures": 1, "exploited_open": 0, "overdue": 0,
                                       "risk": 270}))
        historic = self.request("GET", "/deployments/dep-a?as_of=9", "ops")
        exposures = self.request("GET", "/exposures", "ops")
        process = self.process
        self.stop()
        self.assertEqual(process.returncode, -signal.SIGKILL)
        self.start()
        self.assertEqual(self.request("GET", "/summary", "ops")[1]["day"], 11)
        self.assertEqual(self.request("GET", "/summary?as_of=9", "ops")[1]["open_exposures"], 0)
        self.assertEqual(self.request("GET", "/summary?as_of=10&known=10", "ops"), known)
        self.assertEqual(self.request("GET", "/deployments/dep-a?as_of=9", "ops"), historic)
        self.assertEqual(self.request("GET", "/exposures", "ops"), exposures)
        self.assertEqual(self.request("POST", "/releases", "feed-rotated", body, "accepted"), accepted)
        self.assertEqual(self.request("POST", "/releases", "feed-rotated", body, "refused"), refused)
        self.assertEqual(self.request("POST", "/advisories/ADV/exploited", "feed-rotated", {"day": 11, "since": 10},
                                      "flag"), flag)
        self.assertEqual(self.request("POST", "/acceptances", "team-a", acceptance, "risk"), accepted_risk)
        self.assertEqual(self.request("POST", "/deployments/dep-a/scans", "scanner", late, "late"), late_response)
        self.assertEqual(self.request("POST", "/deployments/dep-a/scans", "scanner", dict(scan, day=12), "subsequent")[0],
                         200)
        self.assertEqual(self.request("GET", "/exposures", "ops")[1]["exposures"][0]["accepted_until"], 22)

    def test_c01_c36_runnable_packaging_has_no_nested_repository(self):
        dockerfile = (STAGE / "Dockerfile").read_text()
        runbook = (STAGE / "RUN.md").read_text()
        self.assertIn('CMD ["python", "-m", "exposure.http"]', dockerfile)
        self.assertIn("docker build -t exposure-stage-4 . && docker run -d", runbook)
        self.assertIn("docker kill -s KILL exposure-stage-4", runbook)
        self.assertIn("/health", runbook)
        self.assertEqual(list(STAGE.rglob(".git")), [])

    def test_c29_c31_legacy_floors_survive_stage_three_transfer_and_abrupt_restart(self):
        release = {"day": 5, "package": "pkg", "version": "1.0.0"}
        code = """
import json, sys
from exposure.service import Service
service = Service(":memory:")
for path, auth, key, body in json.load(sys.stdin):
    status, _ = service.handle("POST", path, authorization=auth, key=key, raw=json.dumps(body).encode())
    assert status in (201, 204)
sys.stdout.buffer.write(service.handle("GET", "/_test/export")[1])
service.close()
"""

        def legacy_export(stage, requests):
            result = subprocess.run(
                [sys.executable, "-B", "-c", code], cwd=STAGE.parent / f"stage-{stage}",
                input=json.dumps(requests).encode(), check=True, capture_output=True, timeout=10,
            )
            return json.loads(result.stdout)

        stage_one = legacy_export(1, [
            ("/_test/reset", None, None, initial_setup()),
            ("/releases", credential("feed"), "legacy-release", release),
        ])
        stage_two = legacy_export(2, [("/_test/import", None, None, stage_one)])
        self.start()
        for stage, export, day_zero_status in ((1, stage_one, 200), (2, stage_two, 422)):
            with self.subTest(stage=stage):
                self.assertEqual(self.request("POST", "/_test/import", body=export)[0], 204)
                self.assertEqual(self.request("POST", "/plans", "ops", {"day": 8, "slots": 0}, "new-plan")[0], 201)
                status, transferred = self.request("GET", "/_test/export")
                self.assertEqual(status, 200)
                self.assertEqual(self.request("POST", "/_test/import", body=transferred)[0], 204)

                process = self.process
                self.stop()
                self.assertEqual(process.returncode, -signal.SIGKILL)
                self.start()

                for path in ("/summary", "/deployments/dep-a", "/exposures"):
                    self.assertEqual(self.request("GET", f"{path}?as_of=0", "ops")[0], day_zero_status)
                    self.assertEqual(self.request("GET", f"{path}?as_of=5", "ops")[0], 200)
                self.assertEqual(self.request("GET", "/summary", "ops")[1]["day"], 8)
                self.assertEqual(self.request("POST", "/releases", "feed", release, "legacy-release"),
                                 (201, {"release": release}))

    def test_c02_c32_c33_dashboard_bootstrap_and_asset_contract(self):
        self.start()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            for url, content_type in (
                ("/dashboard", "text/html"),
                ("/dashboard.css", "text/css"),
                ("/dashboard.js", "text/javascript"),
                ("/dashboard-icon.svg", "image/svg+xml"),
            ):
                connection.request("GET", url)
                response = connection.getresponse()
                content = response.read().decode()
                self.assertEqual(response.status, 200)
                self.assertTrue(response.getheader("Content-Type").startswith(content_type))
                if url == "/dashboard":
                    self.assertIn('data-testid="dashboard-token" type="password"', content)
                    self.assertIn('id="fleet" hidden', content)
                    self.assertIn('data-testid="dashboard-error" role="alert" hidden', content)
                    for selector in ("dashboard-open", "dashboard-refresh", "summary-day", "summary-overdue",
                                     "summary-open-exposures", "summary-exploited-open", "summary-risk",
                                     "exposures", "exposures-ecosystem"):
                        self.assertIn(f'data-testid="{selector}"', content)
                    self.assertEqual(content.count("<svg "), 2)
                    self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"))
        finally:
            connection.close()
        self.assertEqual(self.request("POST", "/_test/reset", body=initial_setup()), (204, None))
        self.assertEqual(self.request("GET", "/summary")[0], 401)
        self.assertEqual(self.request("GET", "/summary", "team-a")[0], 403)
        self.assertEqual(self.request("GET", "/summary", "ops")[0], 200)


if __name__ == "__main__":
    unittest.main()
