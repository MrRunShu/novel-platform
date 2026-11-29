import { computed } from "vue";
import { lineKindKey, LINES } from "../../labels.js";
import { snippet } from "../../format.js";

const FAR = 10; // 隔了这么多章以上：线段画成淡点线（和记录列表里写"隔了 N 章"是同一个门槛）
const EXCERPT = 22;

// 轨迹：这条线的记录沿"章"排成一条横轴，线段由浅到深，隔得远的一段画点线；悬停节点浮出小卡片，点节点让下面那条记录高亮，双击切换记录的列表和竖线。
// 后端不给全书的章序号，只给相邻两条已确认记录之间隔了几章（gap），所以横轴从这条线的第一条记录量起，不是整本书的章轴。
// 线色取自外层元素的 --lc / --lh。
export default {
  props: {
    records: { type: Array, required: true }, // GET /lines/{id} 的 records（含待确认）
    picked: { type: Number, default: -1 },
    closed: Boolean,
  },
  emits: ["pick", "toggle"],
  setup(props, { emit }) {
    const marks = computed(() => {
      let at = 0;
      const steps = props.records.map((r, i) => {
        if (i > 0) at += r.state === "" ? (r.gap ?? 0) + 1 : 1; // 待确认的记录没有 gap，紧挨着前一条画
        return { r, at };
      });
      const max = Math.max(1, at);
      const n = props.records.length;
      return steps.map(({ r, at: x }, i) => {
        const left = 4 + (x / max) * 92;
        const far = i > 0 && r.state === "" && (r.gap ?? 0) >= FAR;
        return {
          key: r.id,
          left,
          kind: lineKindKey(r.kind),
          pending: r.state !== "",
          far,
          // 线段颜色随记录越来越深：从 0.35 到 1
          fade: 0.35 + 0.65 * (n > 1 ? i / (n - 1) : 1),
          from: i > 0 ? 4 + (steps[i - 1].at / max) * 92 : left,
          live: !props.closed && i === lastConfirmed.value,
          tip: {
            meta: `${LINES.volNo(r.vol_no)}${r.chap_no ? ` · 第 ${r.chap_no} 章` : ""} · `,
            kind: r.kind,
            card: r.card_name,
            excerpt: `「${snippet(r.text, EXCERPT)}」`,
            side: left < 25 ? "left" : left > 80 ? "right" : "mid",
          },
          label: `${r.label || LINES.chapterGone}　${r.kind}`,
        };
      });
    });
    const lastConfirmed = computed(() => props.records.findLastIndex((r) => r.state === ""));
    const ends = computed(() => {
      const [a, b] = [props.records[0], props.records.at(-1)];
      return a ? [`${LINES.volNo(a.vol_no)} · ${a.card_name}`, `${LINES.volNo(b.vol_no)} · ${b.card_name}`] : ["", ""];
    });
    return { marks, ends, emit, LINES };
  },
  template: `
    <div class="axis lit" @dblclick="emit('toggle')">
      <div class="axis__track">
        <div class="axis__base"></div>
        <div v-for="(m, i) in marks" :key="'s' + m.key" v-show="i > 0" class="axis__seg" :class="{ 'axis__seg--far': m.far }"
             :style="{ left: m.from + '%', width: Math.max(m.left - m.from, 0.3) + '%', opacity: m.far ? m.fade * 0.6 : m.fade, '--i': i }"></div>
        <span class="axis__end axis__end--l">{{ ends[0] }}</span>
        <span class="axis__end axis__end--r">{{ ends[1] }}</span>
        <span v-for="(m, i) in marks" :key="m.key" class="axis__wrap" :style="{ left: m.left + '%' }">
          <button type="button" class="axis__dot" :class="['ltrack__node--' + m.kind, { 'axis__dot--pending': m.pending, 'axis__dot--on': picked === i, 'ltrack__node--live': m.live }]"
                  :style="{ '--i': i }" :aria-label="m.label" @click.stop="emit('pick', i)" @dblclick.stop>{{ m.kind === 'end' && !m.pending ? '✓' : '' }}</button>
          <span class="axis__tip" :class="'axis__tip--' + m.tip.side" role="tooltip">
            <span class="axis__tip-meta">{{ m.tip.meta }}<b>{{ m.pending ? LINES.pendingKind(m.tip.kind) : m.tip.kind }}</b></span>
            <span class="axis__tip-card">{{ m.tip.card }}</span>
            <span class="axis__tip-text">{{ m.tip.excerpt }}</span>
            <span v-if="m.pending" class="axis__tip-ai">{{ LINES.aiProposed }}</span>
          </span>
        </span>
      </div>
    </div>`,
};
