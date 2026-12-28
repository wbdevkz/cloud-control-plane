# Cloud control plane

[Java 17–21 implementation](java/) · [Compare two recorded runs](https://wbdevkz.github.io/java-backend-lab/#CloudQuota)

A runnable Python design exercise built with Codex. Create a private network, reserve a virtual machine, and observe asynchronous provisioning. The provider is simulated locally. No credentials, real infrastructure or billable resources are involved.

## Try it locally

Use Python 3.14. Run these commands from the repository root.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python -m flask --app app run --host 127.0.0.1
```

In a second terminal in the same directory:

```sh
source .venv/bin/activate
api=http://127.0.0.1:5000/projects/demo
curl -i -X PUT "$api/network" --json '{"cidr":"10.12.0.0/30"}'
create_vm() {
  curl -sS "$api/servers" -H 'Idempotency-Key: demo-1' --json '{"name":"api","cpu":2}'
}
id=$(create_vm | python -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -sS "$api/servers/$id"
python -m flask --app app drain
create_vm
```

On a fresh database the first response reserves 10.12.0.1 in state `queued`. After the worker runs, the replay returns the same ID in state `active`. Change CPU with the same key to see HTTP 409. Locally persisted state lives in cloud.db.

## Design decisions

```mermaid
sequenceDiagram
    Client->>API: POST /projects/demo/servers + key
    API->>SQLite: BEGIN IMMEDIATE
    API->>SQLite: Check replay, quota and address
    API->>SQLite: Insert queued VM and commit
    API-->>Client: 202 + Location
    Worker->>SQLite: Reserve writer and select queued VM
    Worker->>Worker: Simulate provisioning
    Worker->>SQLite: Mark active and commit
    Client->>API: GET Location
    API-->>Client: 200 active
```

* One immutable RFC1918 subnet per project. Overlap between projects is allowed. A reservation consumes quota immediately, including while queued. Each project has eight vCPUs.
* The VM row doubles as a durable job. There is no gap between reserving capacity and queuing work. The worker exits when idle. A simulated failure rolls back the transaction for a later retry.
* SQLite serializes writers. The concurrency test races 12 requests against the same key, then races 12 different requests against the quota. It checks IDs, admission counts and IP uniqueness.
* This local exercise has no authentication. Project names scope queries but do not grant security. Keep the server on loopback. Deletion, quota release and actual customer data are outside scope.

## Production path

1. Authenticate callers and derive authorized project membership server-side. Add an audit log and rate limits.
2. Use PostgreSQL with per-project locking for capacity reservations and a transactional outbox to publish job identifiers to RabbitMQ.
3. Have Celery workers claim a renewable lease, commit it, then call OpenStack outside the transaction. Reconcile ambiguous timeouts by the stable server ID before retrying. Add bounded retries and explicit failure and cleanup states.
4. Track queue age, provisioning latency, failed reconciliations and quota drift. Show the operation ID and retry status in the UI so support can trace a request.
