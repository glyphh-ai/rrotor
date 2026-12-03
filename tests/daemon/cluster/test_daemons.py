"""N daemons in one event loop, each its cluster and its API: /readyz, GET /v1/cluster, MCP's cluster_status and the
health's `cluster`; a node the head refuses answers 503 to everything but /healthz; serving starts and stops the
cluster."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from rrotord.api.app import make
from rrotord.daemon import Daemon
from tests.daemon.cluster.conftest import Nodes, node_config, until
from tests.fakes import LocalLauncher, ready

KEY = "rk_" + "k" * 30
HOST = "rrotor.acme.com"


class Fleet:
    def __init__(self, nodes: Nodes) -> None:
        self.nodes, self.daemons, self.clients = nodes, list[Daemon](), list[TestClient[Any, Any]]()

    async def add(self, node_id: str, ids: list[str], **extra: Any) -> tuple[Daemon, Any]:
        c = node_config(
            self.nodes.root,
            node_id,
            self.nodes.port(extra.get("folder") or node_id),
            self.nodes.peers(ids),
            runtime_id=str(uuid.uuid4()),
            runtime_token="tok_" + "t" * 20,
            public_host=HOST,
            keys_sha256=(hashlib.sha256(KEY.encode()).hexdigest(),),
            **extra,
        )
        d = Daemon(c, ready(), launcher=LocalLauncher())
        self.daemons.append(d)
        client = TestClient(TestServer(make(d.services())))
        await client.start_server()
        self.clients.append(client)
        await d.cluster.start()
        return d, client

    async def close(self) -> None:
        for d in self.daemons:
            await d.cluster.stop()
        for client in self.clients:
            await client.close()


@pytest.fixture
async def fleet(nodes: Nodes) -> AsyncIterator[Fleet]:
    made = Fleet(nodes)
    yield made
    await made.close()


async def get(client: Any, path: str, auth: bool = True) -> tuple[int, Any]:
    headers = {"Host": HOST, **({"Authorization": f"Bearer {KEY}"} if auth else {})}
    res = await client.get(path, headers=headers)
    return res.status, await res.json()


async def test_three_daemons_admitted_a_fourth_with_a_members_id_refused_and_out_of_the_load_balancer(fleet: Fleet):
    ids = ["n0", "n1", "n2"]
    _, head_api = await fleet.add("n0", ids, cluster_head="n0")
    follower, follower_api = await fleet.add("n1", ids, cluster_head="n0")
    third, third_api = await fleet.add("n2", ids, cluster_head="n0")
    await until(lambda: follower.cluster.ready()[0] and third.cluster.ready()[0])
    twin, twin_api = await fleet.add("n1", ["n0"], cluster_head="n0", folder="n1-twin")
    await until(lambda: twin.cluster.status == "refused")
    for api in (head_api, follower_api, third_api):
        assert await get(api, "/readyz", auth=False) == (200, {"ready": True})
    assert await get(twin_api, "/readyz", auth=False) == (
        503,
        {"ready": False, "reason": "refused", "code": "E_CLUSTER_NODE_ID"},
    )
    assert (await get(twin_api, "/healthz", auth=False))[0] == 200
    status, body = await get(twin_api, "/v1/programs")
    assert (status, body["error"]["code"]) == (503, "E_CLUSTER_NODE_ID")
    status, body = await get(head_api, "/v1/cluster")
    assert status == 200 and (body["role"], body["head"], body["ha"]) == ("head", "n0", False)
    assert not {"tier", "max_nodes", "reason", "serving"} & set(body)
    assert [m["node_id"] for m in body["members"]] == ids and body["refused"][0]["node_id"] == "n1"
    status, health = await get(follower_api, "/v1/health")
    assert status == 200 and health["licence"]["state"] == "none" and "heartbeat" not in health
    assert health["cluster"] | {"cluster_id": None} == {
        "cluster_id": None,
        "node_id": "n1",
        "role": "follower",
        "status": "ready",
        "ready": True,
        "head": "n0",
        "term": 1,
        "members": 3,
        "reason": None,
    }
    res = await follower_api.post(
        "/mcp",
        headers={"Host": HOST, "Authorization": f"Bearer {KEY}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cluster_status"}},
    )
    result = (await res.json())["result"]
    assert result["isError"] is False and result["structuredContent"]["role"] == "follower"


async def test_a_daemon_with_the_cluster_off_serves_standalone(fleet: Fleet):
    d, api = await fleet.add("solo", ["solo"], cluster=False)
    assert d.cluster.supervisor is None and d.cluster.listener is None
    assert await get(api, "/readyz", auth=False) == (200, {"ready": True})
    assert (await get(api, "/v1/cluster"))[1] == {"role": "standalone", "licence": d.licence.view()}
    assert (await get(api, "/v1/health"))[1]["cluster"] == {"role": "standalone"}


async def test_ha_is_the_configs_and_the_cluster_says_so(fleet: Fleet):
    d, api = await fleet.add("solo", ["solo"], cluster_head="solo", cluster_ha=True)
    await until(lambda: d.cluster.role == "head")
    assert d.cluster.ha() is True and (await get(api, "/v1/cluster"))[1]["ha"] is True


async def test_serving_starts_and_stops_the_cluster(nodes: Nodes):
    c = node_config(
        nodes.root,
        "h0",
        nodes.port("h0"),
        nodes.peers(["h0"]),
        runtime_id=str(uuid.uuid4()),
        runtime_token="tok_" + "t" * 20,
        public_host=HOST,
        link=True,
        cluster_head="h0",
    )
    d = Daemon(c, ready(), launcher=LocalLauncher())
    d.link.enabled = False
    stop = asyncio.Event()
    serving = asyncio.create_task(d.serve(stop))
    await until(lambda: d.cluster.role == "head")
    assert d.cluster.identity() == (d.cluster.cluster_id, "head") and d.cluster.cluster_id
    stop.set()
    await asyncio.wait_for(serving, 10)
    assert d.cluster.listener is None and d.cluster.supervisor is None
    assert Path(c.data / "cluster" / "state.json").exists()
