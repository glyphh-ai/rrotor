"""Research-only model access. A descendant can narrow its parent's permission, never widen it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rrotor.http import host_allowed
from rrotord.errors import BadRequest, RrotorError
from rrotord.manifest import HOST, Manifest

OFF = "E_MODEL_OFF"
WHY = "Model access is off. This run cannot use CLIs, agents, connections, local models or model hosts."

# Include the inference endpoints of the built-in CLIs and common third-party gateways.
HOSTS = frozenset(
    {
        "*.anthropic.com",
        "claude.ai",
        "*.claude.ai",
        "claude.com",
        "*.claude.com",
        "*.openai.com",
        "chatgpt.com",
        "*.chatgpt.com",
        "*.openai.azure.com",
        "generativelanguage.googleapis.com",
        "aiplatform.googleapis.com",
        "codeassist.google.com",
        "cloudcode-pa.googleapis.com",
        "daily-cloudcode-pa.googleapis.com",
        "cursor.com",
        "*.cursor.com",
        "*.cursor.sh",
        "*.cursorapi.com",
        "*.x.ai",
        "x.ai",
        "grok.com",
        "*.grok.com",
        "*.githubcopilot.com",
        "api.githubcopilot.com",
        "copilot-proxy.githubusercontent.com",
        "api.mistral.ai",
        "api.deepseek.com",
        "api.groq.com",
        "openrouter.ai",
    }
)

FACTS = {
    "model_calls": "model requests, counting each opaque TLS tunnel as one",
    "calls_made": "program calls requested, including refusals",
    "proposals_made": "proposals requested, including refusals",
    "model_tunnels": "encrypted connections to model hosts with unknown request and token counts",
}


def facts(asked: dict[str, int]) -> dict[str, int]:
    return {
        "model_calls": asked.get("model_calls", 0),
        "calls_made": asked.get("calls", 0),
        "proposals_made": asked.get("proposals", 0),
        "model_tunnels": asked.get("model_tunnels", 0),
    }


@dataclass(frozen=True)
class Models:
    enabled: bool = True
    hosts: frozenset[str] = HOSTS

    @classmethod
    def configured(cls, enabled: bool, extra: str) -> Models:
        names = {name.strip().lower() for name in extra.split(",")} if extra else set()
        if any(not HOST.fullmatch(name) for name in names):
            raise RrotorError("RROTOR_MODEL_HOSTS takes comma-separated host patterns.", code="E_CONFIG")
        return cls(enabled, HOSTS | names)

    def recognizes(self, host: str) -> bool:
        return host_allowed(host, self.hosts)

    def exposed(self, manifest: Manifest) -> bool:
        # Either side can be a wildcard. Two such sets intersect when one suffix contains the other.
        declared = manifest.egress()
        return bool(declared) and (
            any(self.recognizes(h) for h in declared) or any(host_allowed(h, declared) for h in self.hosts)
        )

    def refuses(self, manifest: Manifest) -> bool:
        return bool(
            manifest.kind == "cli"
            or manifest.clis
            or manifest.connections
            or manifest.local_model
            or self.exposed(manifest)
        )


def select(policy: Models | None, requested: str | None, chain: dict[str, Any] | None) -> str | None:
    inherited = (chain or {}).get("model")
    if policy is None:
        if requested is not None or inherited is not None:
            raise BadRequest("The model switch requires RROTOR_RESEARCH=on.", code="E_RESEARCH")
        return None
    if requested not in (None, "on", "off"):
        raise BadRequest("model must be on or off.", code="E_MODEL")
    if not policy.enabled or inherited == "off" or requested == "off":
        return "off"
    return "on"
