"""把模型的回复解析成结构化结果，以及验收规则：统一放在这里。

解析失败一律抛 AgentOutputError。结果都是字典/列表（可直接进 LangGraph 的状态）。
"""

import json
import re
from typing import Optional

from novel_platform.errors import AgentOutputError


def extract_json(text: str) -> dict:
    """从回复里取出第一个完整的 JSON 对象。用 raw_decode 只读一个完整的值，
    JSON 后面再附带花括号的话也不影响（"第一个 { 到最后一个 }"会把多余文字包进去）。"""
    decoder = json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            data, _ = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            pos = text.find("{", pos + 1)
            continue
        if isinstance(data, dict):
            return data
        pos = text.find("{", pos + 1)
    raise AgentOutputError("模型回复里找不到可解析的 JSON 对象")


def section(text: str, start_tag: str, end_tag: Optional[str] = None) -> str:
    """取 start_tag 之后、end_tag 之前的文本；没有 end_tag（模型漏写）则取到结尾；找不到 start_tag 返回空串。"""
    start = text.find(start_tag)
    if start == -1:
        return ""
    start += len(start_tag)
    end = text.find(end_tag, start) if end_tag else -1
    return (text[start:] if end == -1 else text[start:end]).strip()


def parse_chapter(reply: str) -> dict:
    """{"title", "body", "new_facts"}。长正文用【标签】而不是 JSON：引号和换行放进 JSON 字符串偶尔转义出错。"""
    title = section(reply, "【标题】", "【正文】")
    body = section(reply, "【正文】", "【新增事实】")
    if not title or not body:
        raise AgentOutputError("章节缺少【标题】或【正文】")
    new_facts = []
    for line in section(reply, "【新增事实】").splitlines():
        # 只收以列表符号或编号开头、且后面有内容的行："以上为本章事实。"这类收尾说明、
        # 单独的 "-"、分隔线 "---"、加粗 "**x**" 都不是事实（符号后跟空白，或直接跟正文但不是 -- / ** 这类重复符号；编号后可以直接跟正文）
        m = re.match(r"^\s*(?:[-•*](?:\s+|(?![-*]))|\d+[.、)）]\s*)(\S.*)$", line)
        if m:
            new_facts.append(m.group(1).strip())
    return {"title": title, "body": body, "new_facts": new_facts}


def parse_verdicts(reply: str, facts: list[dict]) -> list[dict]:
    """吃书检查的验收标准：不整体打分，把每条事实单独拎出来，逐条给 ok / conflict，
    conflict 必须引用本章原文。返回与 facts 同序的 [{"fact_id", "verdict", "quote"}]。"""
    results = extract_json(reply).get("results")
    if not isinstance(results, list):
        raise AgentOutputError("缺少 results 列表")

    verdicts: dict[int, dict] = {}
    for item in results:
        try:
            raw_id, verdict = item["id"], item["verdict"]
        except (KeyError, TypeError) as exc:
            raise AgentOutputError(f"results 条目格式不对: {item!r}") from exc
        # bool 是 int 的子类，True 会被悄悄当成编号 1，所以显式排除
        if isinstance(raw_id, bool) or not isinstance(raw_id, int):
            raise AgentOutputError(f"id 必须是整数: {raw_id!r}")
        if verdict not in ("ok", "conflict"):
            raise AgentOutputError(f"未知的 verdict: {verdict!r}")
        quote = str(item.get("quote") or "").strip()  # null 不能变成字符串 "None"
        if verdict == "conflict" and not quote:  # 空证据的 conflict 不可核查
            raise AgentOutputError(f"事实 {raw_id} 判为 conflict 却没有引用原文")
        if raw_id in verdicts:  # 先 conflict 后 ok 不能让后一条悄悄覆盖前一条
            raise AgentOutputError(f"事实 {raw_id} 出现了多个结论")
        verdicts[raw_id] = {"fact_id": raw_id, "verdict": verdict, "quote": quote}

    # 漏判不能当通过："没有结论"不等于"没有矛盾"
    missing = [f["id"] for f in facts if f["id"] not in verdicts]
    if missing:
        raise AgentOutputError(f"模型漏判了事实: {missing}")
    return [verdicts[f["id"]] for f in facts]
