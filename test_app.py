from concurrent.futures import ThreadPoolExecutor

import pytest

from app import create_app, provision_one


@pytest.fixture
def app(tmp_path):
    instance = create_app(f"sqlite:///{tmp_path}/test.db")
    instance.testing = True
    assert network(instance).status_code == 201
    yield instance
    instance.extensions["engine"].dispose()


def network(app, cidr="10.0.0.0/30", project="demo"):
    return app.test_client().put(f"/projects/{project}/network", json={"cidr": cidr})


def vm(app, name="api", cpu=1, key=None, project="demo"):
    return app.test_client().post(
        f"/projects/{project}/servers",
        headers={"Idempotency-Key": key or name},
        json={"name": name, "cpu": cpu},
    )


def test_replay_and_worker(app):
    first = vm(app)
    assert first.status_code == 202
    assert first.json["address"] == "10.0.0.1"
    assert vm(app).json == first.json
    assert vm(app, cpu=2).status_code == 409
    assert vm(app, key="another").status_code == 409
    result = app.test_cli_runner().invoke(args=["drain"])
    assert result.exit_code == 0 and "Provisioned 1" in result.output
    assert app.test_client().get(first.location).json["status"] == "active"
    assert vm(app).json["status"] == "active"
    assert not provision_one(app.extensions["engine"])


def test_failed_job_can_retry(app):
    def fail(_):
        raise RuntimeError("interrupted")

    vm(app)
    with pytest.raises(RuntimeError):
        provision_one(app.extensions["engine"], fail)
    assert vm(app).json["status"] == "queued"
    assert provision_one(app.extensions["engine"])


def test_isolated_projects(app):
    a = vm(app)
    assert vm(app, project="b").status_code == 404
    assert network(app, project="b").status_code == 201
    assert vm(app, project="b").json["id"] != a.json["id"]
    assert app.test_client().get(a.location.replace("/demo/", "/b/")).status_code == 404


def test_capacity(app):
    assert network(app).status_code == 200
    assert network(app, "10.1.1.0/24").status_code == 409
    vm(app)
    assert vm(app, "two").json["address"] == "10.0.0.2"
    assert vm(app, "three").json["error"] == "Subnet full"


@pytest.mark.parametrize("value", [True, 0, "4", 3, 5])
def test_bad_cpu(app, value):
    assert vm(app, cpu=value).status_code == 400


@pytest.mark.parametrize("value", ["192.168.0.1/24", "8.8.8.0/24", "::/24", "10.0.0.0/8", None])
def test_bad_network(app, value):
    assert network(app, value).status_code == 400


def test_parallel_requests(app):
    assert network(app, "10.0.0.0/24", "race").status_code == 201
    with ThreadPoolExecutor(8) as pool:
        copies = list(pool.map(lambda _: vm(app), range(12)))
        jobs = list(pool.map(lambda n: vm(app, str(n), 2, project="race"), range(12)))
    assert len({r.json["id"] for r in copies}) == 1
    assert sum(r.status_code == 202 for r in copies) == 1
    assert sorted(r.status_code for r in jobs) == [202] * 4 + [409] * 8
    assert len({r.json["address"] for r in jobs if r.status_code == 202}) == 4
