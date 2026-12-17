"""只用合成原生消息驱动事件stage；没有Host或模型请求。"""

import json
from typing import cast

from packages.core_v3.research.state_machine import JsonValue
from tests.v3.forecast.test_event_support import view
from tests.v3.research.test_event_research_support import EventEnvironment
from tests.v3.research.test_model_turn_support import Backend


class EventBackend(Backend):
    def __init__(self, env: EventEnvironment) -> None:
        super().__init__()
        self.env = env
        self.bad_evidence = False

    def response(self, task: str) -> dict[str, JsonValue]:
        ids = tuple(source.source_id for source in self.env.sources)
        if task == "event:evidence":
            quotes = (
                '"Forecast":"0.2%"',
                '"Forecast":"0.3%"',
                "SYNTHETIC shared materials can correlate subjective estimates.",
                "SYNTHETIC CPI alone does not identify crypto causality.",
            )
            return {
                "items": [
                    {
                        "role": "counter" if i == 3 else "key",
                        "claim": "SYNTHETIC claim " + str(i),
                        "quote": "not in original" if self.bad_evidence else quote,
                        "source_id": ids[i],
                    }
                    for i, quote in enumerate(quotes)
                ]
            }
        if task.startswith("event:forecast:"):
            result = view(task.rsplit(":", 1)[1]).model_dump(mode="json")
            result["source_ids"] = list(ids)
            return {
                "view": cast(dict[str, JsonValue], result),
                "rationale": "SYNTHETIC uncalibrated joint subjective estimate.",
                "scenario_reasons": {
                    row["scenario_id"]: "SYNTHETIC conditional hypothesis."
                    for row in result["scenarios"]
                },
                "causal_limitations": ["No causal identification; shared information."],
            }
        assert task == "event:review:independent"
        return {
            "verdict": "approve",
            "findings": [],
            "source_ids": list(ids),
            "rationale": "SYNTHETIC research-only unknowns disclosed.",
            "execution_authorized": False,
        }

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        reply = await super().rpc(method, request, rpc_id)
        if method == "session/prompt":
            content = cast(list[dict[str, JsonValue]], request["content"])
            prompt = json.loads(cast(str, content[0]["text"]))
            session_id = cast(str, request["sessionId"])
            event = cast(dict[str, JsonValue], self.history[session_id][-2]["event"])
            data = cast(dict[str, JsonValue], event["data"])
            data["message"] = {
                "content": [{"type": "text", "text": json.dumps(self.response(prompt["task"]))}]
            }
        return reply
