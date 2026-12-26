"""会思考的 DeepSeek：ChatDeepSeek 收下思考的内容，却不发回去；这里在组请求时补上。"""

from typing import Any

from langchain_core.messages import AIMessage
from langchain_deepseek import ChatDeepSeek


class ThinkingDeepSeek(ChatDeepSeek):
    """选了 reasoning_effort 才思考；没选和选了 none 都关着（DeepSeek 自己默认是开的，none 它也不认，关要用另一个开关）。"""

    def _get_request_payload(self, input_: Any, *, stop: list[str] | None = None, **kwargs: Any) -> dict:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        thinks = self.reasoning_effort not in (None, "none")
        if not thinks:
            payload.pop("reasoning_effort", None)
        payload["extra_body"] = {"thinking": {"type": "enabled" if thinks else "disabled"}}
        if payload.get("tools"):  # 官方规矩：带工具时以前每一轮的思考都要发回，少了返回 400；不带工具的不用发
            for message, sent in zip(self._convert_input(input_).to_messages(), payload["messages"], strict=True):
                if not isinstance(message, AIMessage):
                    continue
                thought = message.additional_kwargs.get("reasoning_content") or ""
                # 没思考过的（关着思考、别家模型、停在半路的）也得有这一项，只能给空的
                if thought or thinks:
                    sent["reasoning_content"] = thought
        return payload
