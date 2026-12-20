# Run Exposure Stage 1

From the `stage-1` directory, build the image and start the API.

```sh
docker build -t exposure-stage-1 . && docker run -e PORT=8080 -p 8080:8080 exposure-stage-1
```

From another terminal, check readiness.

```sh
curl -fsS http://localhost:8080/health
```

Change the first port in `-p` to use a different host port. Change both `PORT` and the second port in `-p` to use a different container port. The service uses Python's standard library with no runtime network dependencies.

The SQLite database lives in `/app/data` and survives restarting the same container. Attach a named volume with `-v exposure-stage-1-data:/app/data` to retain the database when replacing the container. The unauthenticated `/_test/` endpoints can replace state or export tokens, so keep this service on an isolated test network.

Run the test suite from `stage-1` with Python 3.11 or newer.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```
