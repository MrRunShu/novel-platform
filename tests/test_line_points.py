"""frontend/js/lines/linePoints.js：线页面上记录和节点合成一份"点"的顺序（用 node 直接跑这个纯函数模块）。"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE = (Path(__file__).resolve().parent.parent / "frontend" / "js" / "lines" / "linePoints.js").as_uri()

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="没有装 node")


def points(records, nodes, draft=None) -> list[tuple[str, str]]:
    """跑 linePoints，返回每个点的 (key, state)。"""
    script = (
        f"import {{ linePoints }} from {json.dumps(MODULE)};"
        f"const got = linePoints({json.dumps(records)}, {json.dumps(nodes)}, {json.dumps(draft)});"
        "console.log(JSON.stringify(got.map((p) => [p.key, p.state])));"
    )
    out = subprocess.run(
        ["node", "--input-type=module"], input=script, capture_output=True, text=True, encoding="utf-8", check=True
    )
    return [tuple(x) for x in json.loads(out.stdout)]


def rec(rid, vol, gap=0):
    return {"id": rid, "vol_no": vol, "gap": gap, "state": ""}


def node(nid, vol, state="plan", record_ids=()):
    return {
        "id": nid,
        "node": state,
        "record_ids": list(record_ids),
        "goal": nid,
        "volume": {"id": f"v{vol}", "position": vol},
    }


def test_written_node_takes_its_records_place():
    got = points([rec("r1", 1), rec("r2", 1), rec("r3", 1)], [node("a", 1, "written", ["r2", "r3"])])
    assert got == [("r1", "record"), ("a", "written")]


def test_plan_nodes_go_after_the_records_of_their_volume():
    records = [rec("r1", 1), rec("r2", 2), rec("r3", 3)]
    nodes = [node("p1", 1), node("p2", 2), node("p2b", 2), node("p4", 4)]
    got = points(records, nodes)
    assert [k for k, _ in got] == ["r1", "p1", "r2", "p2", "p2b", "r3", "p4"]


def test_plan_node_of_an_early_volume_goes_first_and_drafts_follow_the_same_rule():
    got = points([rec("r2", 2)], [node("p1", 1)], {"volume": {"id": "v2", "position": 2}, "nodes": [{"goal": "草稿"}]})
    assert [k for k, _ in got] == ["p1", "r2", "draft:0"]
