"""Live events across nodes (docs/specs/app-server.md, 7): what a node's runs emit is published on the shared
Redis (`rrotor:<id>:events`), and every node hands what the others published to its own followers
(rrotord/streams.py). A follower of an app on any node sees every node's events. With no Redis there is one node,
and nothing to carry."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from rrotord.cache import Cache
from rrotord.streams import Streams

log = logging.getLogger("rrotor.relay")


class Relay:
    def __init__(self, cache: Cache, streams: Streams, node: str) -> None:
        self.cache, self.streams, self.node = cache, streams, node
        self.channel = cache.key("events")
        self.sending: set[asyncio.Task[None]] = set()

    def send(self, event: dict[str, Any]) -> None:
        """An event emitted here, told to the other nodes (in the background: an emit never waits on Redis)."""
        if not self.cache.shared:
            return
        data = json.dumps({"node": self.node, "event": event}, separators=(",", ":"), default=str).encode()
        task = asyncio.create_task(self.cache.publish(self.channel, data))
        self.sending.add(task)
        task.add_done_callback(self.sending.discard)

    def received(self, data: bytes) -> None:
        """What a node published: handed to this node's followers, unless it is this node's own or unreadable."""
        try:
            message = json.loads(data)
            node, event = message["node"], message["event"]
            if node != self.node:
                self.streams.deliver({**event, "id": int(event["id"]), "program": str(event["program"])})
        except (ValueError, KeyError, TypeError) as err:
            log.warning("an event from another node was not read: %s", err)

    async def run(self) -> None:
        """Until cancelled: every other node's events, delivered here."""
        async for data in self.cache.listen(self.channel):
            self.received(data)
