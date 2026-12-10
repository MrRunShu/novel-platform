import { computed } from "vue";
import { LINES } from "../../labels.js";
import { snippet } from "../../format.js";

const FAR = 10; // 隔了这么多章以上：线段画成淡点线（和记录列表里写"隔了 N 章"是同一个门槛）
const EXCERPT = 22;

// 轨迹：这条线的"点"（lines/linePoints.js：记录和节点合成的一份）沿"章"排成一条横轴，线段由浅到深，隔得远的一段画点线；
// 悬停节点浮出小卡片，点一个点让下面那一项高亮，双击切换记录的列表和竖线。
// 后端不给全书的章序号，只给相邻两条已确认记录之间隔了几章（gap），所以横轴从这条线的第一个点量起，不是整本书的章轴：
// 记录点和带记录的节点按 gap 排（待确认的紧挨前一个），其余的点各往后一步。
// 画法按点的状态：已确认的记录和已并入的节点是实心点；写完待并入是实线线色圈、浅线色心，通向它的线段半透明；
// 计划节点是白心虚线圈、虚线段，不可点，只有悬停提示。线色取自外层元素的 --lc / --lh。
export default {
  props: {
    points: { type: Array, required: true }, // linePoints 的结果
    picked: { type: Number, default: -1 }, // 点的下标
    closed: Boolean,
  },
  emits: ["pick", "toggle"],
  setup(props, { emit }) {
    const confirmedRecord = (p) => p.type === "record" && p.record.state === "";
    // 横轴上的位置（步数），max 是最远那一点
    const layout = computed(() => {
      let at = 0;
      const steps = props.points.map((p, i) => {
        if (i > 0) at += p.records.length && p.records[0].state === "" ? (p.gap ?? 0) + 1 : 1;
        return at;
      });
      return { steps, max: Math.max(1, steps.at(-1) ?? 0) };
    });
    const place = (at) => 4 + (at / layout.value.max) * 92;
    const lastConfirmed = computed(() => props.points.findLastIndex((p) => confirmedRecord(p) || p.state === "merged"));
    const marks = computed(() => {
      const { steps } = layout.value;
      const n = props.points.length;
      return props.points.map((p, i) => {
        const left = place(steps[i]);
        const side = left < 25 ? "left" : left > 80 ? "right" : "mid";
        const head = p.records[0];
        const live = !props.closed && i === lastConfirmed.value;
        const solid = p.state === "record" || p.state === "merged"; // 线段照旧由浅到深的两种
        const far = solid && i > 0 && head?.state === "" && (p.gap ?? 0) >= FAR;
        const fade = 0.35 + 0.65 * (n > 1 ? i / (n - 1) : 1); // 线段颜色随点越来越深：从 0.35 到 1
        const base = {
          key: p.key,
          left,
          from: i > 0 ? place(steps[i - 1]) : null,
          seg: { "axis__seg--far": far, "axis__seg--plan": p.state === "plan", "axis__seg--written": p.state === "written" },
          opacity: solid ? (far ? fade * 0.6 : fade) : null,
          clickable: p.records.length > 0,
          side,
        };
        if (p.type === "record") {
          const r = p.record;
          return {
            ...base,
            dot: ["ltrack__node--" + (r.closes_line ? "end" : "step"), { "axis__dot--pending": r.state !== "", "ltrack__node--live": live }],
            mark: r.closes_line && r.state === "" ? "✓" : "",
            pending: r.state !== "",
            meta: `${LINES.volNo(r.vol_no)}${r.chap_no ? ` · 第 ${r.chap_no} 章` : ""}`,
            marks: r.state !== "" ? LINES.pendingTip : LINES.marksOf(r).join("；"),
            card: r.card_name,
            text: `「${snippet(r.text, EXCERPT)}」`,
            label: [r.label || LINES.chapterGone, ...LINES.marksOf(r)].join("　"),
          };
        }
        const vol = LINES.volNo(p.node.volume.position);
        if (p.state === "plan") {
          return {
            ...base,
            dot: p.draft ? "axis__dot--pending" : "axis__dot--plan",
            mark: "",
            pending: p.draft,
            meta: LINES.planTip(vol),
            marks: "",
            card: "",
            text: p.node.goal,
            label: `${LINES.planTip(vol)}　${p.node.goal}`,
          };
        }
        const meta = [vol, p.node.card?.title, p.state === "written" ? LINES.nodeWritten : LINES.nodeMerged].filter(Boolean).join(" · ");
        return {
          ...base,
          dot: p.state === "written" ? "axis__dot--written" : ["ltrack__node--step", { "ltrack__node--live": live }],
          mark: "",
          pending: false,
          meta,
          marks: "",
          card: "",
          text: head ? `「${snippet(head.text, EXCERPT)}」` : p.node.goal, // 没有记录写场景目标
          label: `${meta}　${head ? head.text : p.node.goal}`,
        };
      });
    });
    const endText = (p) => (!p ? "" : p.type === "record" ? `${LINES.volNo(p.record.vol_no)} · ${p.record.card_name}` : LINES.volNo(p.node.volume.position));
    const ends = computed(() => [endText(props.points[0]), props.points.length > 1 ? endText(props.points.at(-1)) : ""]);
    return { marks, ends, emit, LINES };
  },
  template: `
    <div class="axis lit" @dblclick="emit('toggle')">
      <div class="axis__track">
        <div class="axis__base"></div>
        <div v-for="(m, i) in marks" :key="'s' + m.key" v-show="m.from !== null" class="axis__seg" :class="m.seg"
             :style="{ left: m.from + '%', width: Math.max(m.left - m.from, 0.3) + '%', opacity: m.opacity, '--i': i }"></div>
        <span class="axis__end axis__end--l">{{ ends[0] }}</span>
        <span class="axis__end axis__end--r">{{ ends[1] }}</span>
        <span v-for="(m, i) in marks" :key="m.key" class="axis__wrap" :style="{ left: m.left + '%' }">
          <button v-if="m.clickable" type="button" class="axis__dot" :class="[m.dot, { 'axis__dot--on': picked === i }]"
                  :style="{ '--i': i }" :aria-label="m.label" @click.stop="emit('pick', i)" @dblclick.stop>{{ m.mark }}</button>
          <span v-else class="axis__dot" :class="m.dot" :style="{ '--i': i }" role="img" :aria-label="m.label"></span>
          <span class="axis__tip" :class="'axis__tip--' + m.side" role="tooltip">
            <span class="axis__tip-meta">{{ m.meta }}<b v-if="m.marks"> · {{ m.marks }}</b></span>
            <span v-if="m.card" class="axis__tip-card">{{ m.card }}</span>
            <span class="axis__tip-text">{{ m.text }}</span>
            <span v-if="m.pending" class="axis__tip-ai">{{ LINES.aiProposed }}</span>
          </span>
        </span>
      </div>
    </div>`,
};
