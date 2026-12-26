import { computed } from "vue";
import { LINES } from "../../labels.js";
import { snippet } from "../../format.js";

const FAR = 10; // 隔了这么多章以上：线段画成淡点线（和记录列表里写"隔了 N 章"是同一个门槛）
const EXCERPT = 22;

// 轨迹：这条线的记录沿"章"排成一条横轴，线段由浅到深，隔得远的一段画点线；
// 悬停节点浮出小卡片，点一个点让下面那一项高亮，双击切换记录的列表和竖线。
// 后端不给全书的章序号，只给相邻两条已确认记录之间隔了几章（gap），所以横轴从这条线的第一条记录量起，不是整本书的章轴：
// 按 gap 排，待确认的紧挨前一个。线色取自外层元素的 --lc / --lh。
export default {
  props: {
    records: { type: Array, required: true }, // GET /lines/{id} 的 records，已按线上先后排
    picked: { type: Number, default: -1 }, // 记录的下标
    closed: Boolean,
  },
  emits: ["pick", "toggle"],
  setup(props, { emit }) {
    const gapOf = (r) => (r.state === "" ? (r.gap ?? 0) : 0);
    // 横轴上的位置（步数），max 是最远那一点
    const layout = computed(() => {
      let at = 0;
      const steps = props.records.map((r, i) => {
        if (i > 0) at += gapOf(r) + 1;
        return at;
      });
      return { steps, max: Math.max(1, steps.at(-1) ?? 0) };
    });
    const place = (at) => 4 + (at / layout.value.max) * 92;
    const lastConfirmed = computed(() => props.records.findLastIndex((r) => r.state === ""));
    const marks = computed(() => {
      const { steps } = layout.value;
      const n = props.records.length;
      return props.records.map((r, i) => {
        const left = place(steps[i]);
        const pending = r.state !== "";
        const far = i > 0 && gapOf(r) >= FAR;
        const fade = 0.35 + 0.65 * (n > 1 ? i / (n - 1) : 1); // 线段颜色随记录越来越深：从 0.35 到 1
        return {
          key: r.id,
          left,
          from: i > 0 ? place(steps[i - 1]) : null,
          seg: { "axis__seg--far": far },
          opacity: far ? fade * 0.6 : fade,
          side: left < 25 ? "left" : left > 80 ? "right" : "mid",
          dot: ["ltrack__node--" + (r.closes_line ? "end" : "step"), { "axis__dot--pending": pending, "ltrack__node--live": !props.closed && i === lastConfirmed.value }],
          mark: r.closes_line && !pending ? "✓" : "",
          pending,
          meta: [r.volume_name, r.chapter_no ? LINES.bookChapter(r.chapter_no) : ""].filter(Boolean).join(" · "),
          marks: pending ? LINES.pendingTip : LINES.marksOf(r).join("；"),
          card: r.card_name,
          text: `「${snippet(r.text, EXCERPT)}」`,
          label: [r.label || LINES.chapterGone, ...LINES.marksOf(r)].join("　"),
        };
      });
    });
    const endText = (r) => (r ? [r.volume_name, r.card_name].filter(Boolean).join(" · ") : "");
    const ends = computed(() => [endText(props.records[0]), props.records.length > 1 ? endText(props.records.at(-1)) : ""]);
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
          <button type="button" class="axis__dot" :class="[m.dot, { 'axis__dot--on': picked === i }]"
                  :style="{ '--i': i }" :aria-label="m.label" @click.stop="emit('pick', i)" @dblclick.stop>{{ m.mark }}</button>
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
