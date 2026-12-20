# Run Exposure Stage 3

From the `stage-3` directory, build the image and start the service in the background.

```sh
docker build -t exposure-stage-3 . && docker run -d --name exposure-stage-3 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-stage-3
```

Check readiness and open the dashboard at http://localhost:8080/dashboard. Enter the current ops token and select **Open dashboard**.

```sh
curl -fsS --retry 10 --retry-connrefused http://localhost:8080/health
```

The service starts with an empty database. On an isolated test network, seed it with the reset endpoint or restore an export from an earlier instance.

```sh
curl -fsS -X POST -H 'Content-Type: application/json' --data-binary @export.json http://localhost:8080/_test/import
```

Store export files privately. The unauthenticated test endpoints can export tokens and replace state. The dashboard and API use only the local service at runtime.

Stage 3 imports Stage 1 and Stage 2 exports and keeps their completed responses. A direct Stage 1 import supports `as_of` from day 0. A Stage 2 import supports `as_of` from the export's last accepted day, including exports from Stage 2 instances that imported Stage 1 data. A Stage 3 export preserves its available history.

The SQLite database at `/app/data/exposure.sqlite3` survives stopping and restarting the same container. To retain it when replacing the container, mount a named volume with `-v exposure-stage-3-data:/app/data` at startup. To use a different host port, change the first port in `-p`. To change the container port, also change `PORT` and the last port in `-p`.

On a disposable instance, verify recovery from an abrupt stop after seeding state and saving a response and its idempotency key.

```sh
docker kill -s KILL exposure-stage-3
docker wait exposure-stage-3
docker start exposure-stage-3
curl -fsS --retry 10 --retry-connrefused http://localhost:8080/health
```

The exit status printed by `docker wait` is 137. After readiness, repeat the saved request with the same key and compare its status and response body.

Run the local tests with Python 3.11 or newer.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```
