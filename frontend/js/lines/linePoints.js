// 线页面上的"点"：记录和节点（挂在这条线上的节拍）合成一份按顺序排好的列表，轨迹和两种记录画法都只收这一份。
// 一个节点从计划到写成始终是同一个点：后端给每个节点 node（plan／written／merged）和分到的 record_ids；
// 写完待并入、已并入的节点一定有记录（没有记录的后端算计划），它把这些记录收进来，放在第一条记录的位置上，这些记录不再单独成点。
// 计划节点（和看稿时的草稿节点）按卷插进去：放在卷号不大于它的最后一个点之后（同卷的放在这一卷的记录之后），彼此保持节拍顺序。
// 每个点：{key, type: "record" | "node", state: "record" | "plan" | "written" | "merged", record?, node?, records, gap, draft}
//   record  记录点的那条记录（GET /lines/{id} 的 records 里的一项）；
//   node    节点的计划原文（场景目标、主角变化、理由、埋下、收了哪笔、备注）、卷、卡；
//   records 这个点下的记录（记录点就是它自己），按线上先后；gap 取第一条记录的（排轴用）。

function planOf(beat, draft) {
  return {
    goal: beat.goal, change: beat.change, why: beat.why, note: beat.note, plant: beat.plant,
    closeText: draft ? beat.close_what : beat.close_seed?.what ?? "", card: beat.card ?? null,
  };
}

// 点在第几卷：记录取它的卷号快照（没记位置的是 0），节点取节拍所在的卷
const volOf = (p) => (p.type === "record" ? p.record.vol_no ?? 0 : p.node.volume.position);

function insertByVolume(points, p) {
  const v = volOf(p);
  points.splice(points.findLastIndex((q) => volOf(q) <= v) + 1, 0, p);
}

// records：GET /lines/{id} 的 records（已按线上先后排）；nodes：它的 nodes（按卷、节拍顺序）；draft：看稿时的草稿 {volume, nodes} 或 null
export function linePoints(records, nodes, draft) {
  const owner = new Map(); // 记录 id -> 节点
  for (const n of nodes) for (const id of n.record_ids) owner.set(id, n);
  const points = [];
  const placed = new Set();
  for (const r of records) {
    const n = owner.get(r.id);
    if (!n) {
      points.push({ key: r.id, type: "record", state: "record", record: r, records: [r], gap: r.gap ?? null, draft: false });
    } else if (!placed.has(n.id)) {
      placed.add(n.id);
      const own = records.filter((x) => owner.get(x.id) === n);
      points.push({
        key: n.id, type: "node", state: n.node, node: { ...planOf(n, false), volume: n.volume }, records: own, gap: own[0].gap ?? null, draft: false,
      });
    }
  }
  for (const n of nodes) {
    if (n.node !== "plan") continue;
    insertByVolume(points, { key: n.id, type: "node", state: "plan", node: { ...planOf(n, false), volume: n.volume }, records: [], gap: null, draft: false });
  }
  (draft?.nodes ?? []).forEach((n, i) =>
    insertByVolume(points, {
      key: `draft:${i}`, type: "node", state: "plan", node: { ...planOf(n, true), volume: draft.volume }, records: [], gap: null, draft: true,
    }),
  );
  return points;
}
