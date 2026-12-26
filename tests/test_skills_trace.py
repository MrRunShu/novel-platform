"""show_skills 脚本：从每次模型调用的完整输入里看给了哪些技巧。"""

import importlib.util
import json
from pathlib import Path


def load_script():
    path = Path(__file__).parent / "prompt_check" / "show_skills.py"
    spec = importlib.util.spec_from_file_location("show_skills", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_show_skills_tasks_lists_the_skills_each_non_chat_model_call_was_given(tmp_path):
    """开书各步、规划、起草、写章没有单独的检索记录：从每次模型调用的完整输入里，读「写作技巧」那一节的小标题。"""
    said = {
        "with": "## 可用的写作技巧\n### 技巧甲\n\n#### 主旨\n甲\n\n### 技巧乙\n#### 技巧\n乙\n\n故事想法：\n## 别的",
        "without": "## 本步任务\n没有技巧",
    }
    blobs = [
        {"type": "blob", "sha256": k, "text": json.dumps({"type": "human", "content": v}, ensure_ascii=False)}
        for k, v in said.items()
    ]
    with_skills = {
        "kind": "request",
        "time": "2026-12-11T21:10:23+01:00",
        "block": "故事卡",
        "role": "chapter_outline",
        "messages": ["with"],
    }
    without = {"kind": "request", "time": "2026-12-11T21:11:00+01:00", "messages": ["without"]}
    lines = [
        *(json.dumps(b, ensure_ascii=False) for b in blobs),
        json.dumps(with_skills, ensure_ascii=False),
        json.dumps(without),
        "不是 JSON",
        json.dumps({"kind": "action"}),
    ]
    script = load_script()
    assert script.render_tasks(lines).splitlines() == [
        "21:10:23 故事卡（chapter_outline）",
        "  1. 技巧甲",
        "  2. 技巧乙",
    ]
    book = tmp_path / "书" / "轨迹" / "页面任务"
    book.mkdir(parents=True)
    (book / "一.jsonl").write_text("\n".join(lines), encoding="utf-8")
    (tmp_path / "书" / "轨迹" / "页面操作.jsonl").write_text("{}", encoding="utf-8")
    assert [p.name for p in script.task_files(tmp_path)] == ["一.jsonl"]
