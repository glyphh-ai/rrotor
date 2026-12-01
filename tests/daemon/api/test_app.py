from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from rrotord.api.app import make
from rrotord.api.routes import BODY_MAX
from tests.daemon.api.conftest import PORT, services
from tests.fakes import token


def test_the_app_takes_a_bundle_sized_body(tmp_path, short_dir):
    app = make(services(tmp_path, short_dir, token()))
    assert app._client_max_size == BODY_MAX


async def test_a_node_its_cluster_refused_serves_only_its_health_and_says_why(tmp_path, short_dir):
    secret = token()
    s = services(tmp_path, short_dir, secret)
    refusal = {"code": "E_CLUSTER_REMOVED", "message": "This node was removed from its cluster."}
    seen: dict[str, Any] = {"role": "standalone", "status": "joining"}
    cluster = SimpleNamespace(
        status="joining",
        refusal=refusal,
        member=False,
        role="standalone",
        ready=lambda: (False, refusal["message"], refusal["code"]),
        short=lambda: seen,
        view=lambda: seen,
    )
    s.cluster = cast(Any, cluster)
    client: TestClient[web.Request, web.Application] = TestClient(
        TestServer(make(s)), headers={"Host": f"127.0.0.1:{PORT}", "Authorization": f"Bearer {secret}"}
    )
    await client.start_server()
    try:
        assert (await client.get("/v1/programs")).status == 200  # not refused (yet): served as ever
        cluster.status = "refused"
        res = await client.get("/v1/programs")
        assert (res.status, (await res.json())["error"]) == (503, refusal)
        assert (await client.get("/healthz")).status == 200
        res = await client.get("/readyz")
        assert res.status == 503
        for path in ("/v1/health", "/v1/cluster"):
            assert (await client.get(path)).status == 200, path
    finally:
        await s.runner.shutdown()
        await client.close()
