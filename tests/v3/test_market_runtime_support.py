"""合成原生五会话模型答复，只用于离线验证实际六阶段装配。"""

import json
from datetime import datetime, timedelta
from typing import cast

from packages.core_v3.research.state_machine import JsonValue

from .research.test_model_turn_support import Backend, frames
from .test_public_inputs_support import NOW


class TickClock:
    def __init__(self) -> None:
        self.current = NOW

    def __call__(self) -> datetime:
        self.current += timedelta(microseconds=1)
        return self.current


class RuntimeBackend(Backend):
    def __init__(self) -> None:
        super().__init__()
        self.sources: list[str] = []
        self.prompts: list[str] = []

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        if method != "session/prompt":
            return await super().rpc(method, request, rpc_id)
        self.calls.append(method)
        content = cast(list[dict[str, JsonValue]], request["content"])
        text = cast(str, content[0]["text"])
        self.prompts.append(text)
        if text.startswith("仅使用下列冻结材料"):
            material = cast(dict[str, JsonValue], json.loads(text.split("\n", 1)[1]))
            sources = cast(list[dict[str, JsonValue]], material["sources"])
            selected = sources[-4:]
            self.sources = [cast(str, item["source_id"]) for item in selected]
            output: dict[str, JsonValue] = {
                "items": [
                    {
                        "role": "key" if index < 3 else "counter",
                        "claim": f"synthetic evidence {index}",
                        "quote": cast(str, item["material"])[:20],
                        "source_id": item["source_id"],
                    }
                    for index, item in enumerate(selected)
                ]
            }
        elif text.startswith("你是独立审核者"):
            output = {
                "verdict": "approve",
                "summary": "synthetic approval, not real research",
                "findings": [],
            }
        else:
            output = {
                "probabilities": {"up": 0.25, "down": 0.25, "neutral": 0.5},
                "adjustment_reason": "synthetic uncalibrated estimate",
                "evidence_source_ids": [self.sources[0]],
            }
        session = cast(str, request["sessionId"])
        history = self.history.setdefault(session, [])
        generated = frames(rpc_id, len(history), len(history) // 4)
        data = cast(dict[str, JsonValue], cast(dict[str, JsonValue], generated[2]["event"])["data"])
        data["message"] = {"content": [{"type": "text", "text": json.dumps(output)}]}
        history.extend(generated)
        return {"accepted": True}
