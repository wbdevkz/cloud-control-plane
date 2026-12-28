"""One private network per project. SQLite is the durable work queue."""
from contextlib import contextmanager
from ipaddress import ip_network
import re
from uuid import uuid4

import click
from flask import Flask, abort, request
from sqlalchemy import Integer, String, UniqueConstraint, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from werkzeug.exceptions import HTTPException


class Base(DeclarativeBase):
    pass


class Network(Base):
    __tablename__ = "networks"
    project: Mapped[str] = mapped_column(primary_key=True)
    cidr: Mapped[str]


class Server(Base):
    __tablename__ = "servers"
    __table_args__ = (
        UniqueConstraint("project", "key"),
        UniqueConstraint("project", "address"),
        UniqueConstraint("project", "name"),
    )
    id: Mapped[str] = mapped_column(primary_key=True)
    project: Mapped[str]
    key: Mapped[str]
    name: Mapped[str]
    cpu: Mapped[int] = mapped_column(Integer)
    address: Mapped[str]
    status: Mapped[str] = mapped_column(String, default="queued")

    def view(self):
        return {k: getattr(self, k) for k in ("id", "name", "cpu", "address", "status")}


@contextmanager
def write(engine):
    # Reserve the writer lock before checking quota, replay keys or free IPs.
    with Session(engine) as db, db.begin():
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield db


def provision_one(engine, simulate=lambda server: None):
    with write(engine) as db:
        server = db.scalar(select(Server).where(Server.status == "queued").limit(1))
        if server is None:
            return False
        simulate(server)  # Local only. No external I/O inside this transaction.
        server.status = "active"
        return True


def valid(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value)


def payload(keys):
    data = request.get_json()
    if not isinstance(data, dict) or set(data) != keys:
        abort(400, "Invalid request fields")
    return data


def create_app(url="sqlite:///cloud.db"):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 8192
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    app.extensions["engine"] = engine

    @app.errorhandler(HTTPException)
    def error(exc):
        return {"error": exc.description}, exc.code

    @app.before_request
    def validate_project():
        if request.view_args and not valid(request.view_args["project"]):
            abort(400, "Invalid project")

    @app.put("/projects/<project>/network")
    def network(project):
        cidr = payload({"cidr"})["cidr"]
        try:
            net = ip_network(cidr) if isinstance(cidr, str) else None
        except ValueError:
            net = None
        if not net or net.version != 4 or not 24 <= net.prefixlen <= 30 or not any(
            net.subnet_of(ip_network(block))
            for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ):
            abort(400, "Use an RFC1918 subnet from /24 to /30")
        with write(engine) as db:
            old = db.get(Network, project)
            if old and old.cidr != str(net):
                abort(409, "Network is immutable")
            if not old:
                db.add(Network(project=project, cidr=str(net)))
            return {"cidr": str(net)}, 200 if old else 201

    @app.post("/projects/<project>/servers")
    def create(project):
        data = payload({"name", "cpu"})
        key = request.headers.get("Idempotency-Key")
        cpu = data["cpu"]
        if not valid(key) or not valid(data["name"]) or type(cpu) is not int or cpu not in (1, 2, 4):
            abort(400, "Supply a key, a name and 1, 2 or 4 vCPU")
        with write(engine) as db:
            net = db.get(Network, project)
            if not net:
                abort(404, "Create a network first")
            rows = list(db.scalars(select(Server).filter_by(project=project)))
            for row in rows:
                if row.key == key:
                    if (row.name, row.cpu) != (data["name"], cpu):
                        abort(409, "Key reused with different parameters")
                    return row.view(), 200
            if any(row.name == data["name"] for row in rows):
                abort(409, "Name taken")
            if sum(row.cpu for row in rows) + cpu > 8:
                abort(409, "Project quota exceeded")
            used = {row.address for row in rows}
            ip = next((str(i) for i in ip_network(net.cidr).hosts() if str(i) not in used), None)
            if ip is None:
                abort(409, "Subnet full")
            vm = Server(id=uuid4().hex, project=project, key=key, address=ip, **data)
            db.add(vm)
            db.flush()
            return vm.view(), 202, {"Location": f"/projects/{project}/servers/{vm.id}"}

    @app.get("/projects/<project>/servers/<sid>")
    def read(project, sid):
        with Session(engine) as db:
            vm = db.get(Server, sid)
            if not vm or vm.project != project:
                abort(404)
            return vm.view()

    @app.cli.command("drain")
    def drain():
        """Process currently queued jobs and exit."""
        count = 0
        while provision_one(engine):
            count += 1
        click.echo(f"Provisioned {count}")

    return app
