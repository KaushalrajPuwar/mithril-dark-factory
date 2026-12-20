# Run Exposure Stage 2

From the `stage-2` directory, build the image and start the service in the background.

```sh
docker build -t exposure-stage-2 . && docker run -d --name exposure-stage-2 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-stage-2
```

Check readiness and open the dashboard at http://localhost:8080/dashboard. Enter the current ops token and select **Open dashboard**.

```sh
curl -fsS http://localhost:8080/health
```

The service starts with an empty database. On an isolated test network, seed it with the reset endpoint or restore an export from an earlier instance.

```sh
curl -fsS -X POST -H 'Content-Type: application/json' --data-binary @export.json http://localhost:8080/_test/import
```

Store export files privately. The unauthenticated test endpoints can export tokens and replace state. The dashboard and API use only the local service at runtime.

The SQLite database at `/app/data/exposure.sqlite3` survives stopping and restarting the same container. To retain it when replacing the container, mount a named volume with `-v exposure-stage-2-data:/app/data` at startup. To use a different host port, change the first port in `-p`. To change the container port, also change `PORT` and the last port in `-p`.

Run the local tests with Python 3.11 or newer.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```
