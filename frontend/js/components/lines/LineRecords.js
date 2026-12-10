import { computed, ref } from "vue";
import PendingActions from "../PendingActions.js";
import LineNodeBody from "./LineNodeBody.js";
import RecordOps from "./RecordOps.js";
import { BEATS, LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

const FAR = 10; // 隔了这么多章以上才写"隔了 N 章"

// 一条线的"点"（lines/linePoints.js：记录和节点合成的一份），两种画法共用：列表（卷名写一次，按故事卡分组）和竖线（串在一条竖线上，线上浅下深）。
// 记录：悬停露"去那一章"和"⋯"（RecordOps），待确认的换成采纳 / 拒绝；埋下、收了什么和汇流、开启新线的去向写在记录下面，点一下跳过去。
// 写完待并入、已并入的节点：里面的内容是 LineNodeBody（两种画法共用），外框和竖线上的点在这里画。
// 计划节点（和看稿时的草稿节点）按卷插在记录中间（见 linePoints）：竖线通向它们的一段画成线色虚线，其余实线；readonly 时不放任何操作。
// 列表里卷换了就写一次卷名（节点后面接别卷的记录也写）。
export default {
  components: { LineNodeBody, PendingActions, RecordOps },
  props: {
    novelId: { type: String, required: true },
    line: { type: Object, required: true }, // GET /lines/{id}
    points: { type: Array, required: true }, // linePoints 的结果
    readonly: Boolean,
    view: { type: String, required: true }, // list | line
    picked: { type: Number, default: -1 }, // 点的下标
    closed: Boolean, // 这条线已收：没有"最新一条在呼吸"
    serials: { type: Object, default: () => ({}) }, // 线 id -> 颜色序号：汇流的拼色点要另一条线的颜色
  },
  emits: ["act", "open-line", "changed"],
  setup(props) {
    const expanded = ref(-1); // 竖线里点开看全文的那一条记录（点的下标）
    const openPlan = ref(""); // 点开看计划原文的那个节点（key）
    const otherSerial = (id) => props.serials[id] ?? 1;
    // 一条记录自己的显示信息：和别的线的关系、埋下和收了什么
    const recordView = (r) => {
      const opened = props.line.opens.find((o) => o.record_id === r.id) ?? null;
      // 开启新线时新线上也记了这一处：只写"开启了 X"，不再重复一句"同时属于 X"
      const mine = r.entries.find((e) => e.line_id === props.line.id);
      // 和别的线的关系：这一行或那一行标了相撞／汇流就写它，都没标只是"同时属于"（AI 写完后把一段原文记在几条线上就是这种）
      const alsos = r.also_in
        .filter((e) => e.line_id !== opened?.id)
        .map((e) => ({ ...e, text: LINES.relationText[e.relation || mine?.relation || ""] }));
      const also = alsos[0] ?? null;
      return { ...r, pending: r.state !== "", opened, alsos, also, marks: LINES.marksOf(r), alsoVars: also ? lineVars(otherSerial(also.line_id), "o") : "" };
    };
    const volNoOf = (p) => (p.type === "record" ? p.record.vol_no : p.node.volume.position);
    const items = computed(() => {
      const n = props.points.length;
      const lastLive = props.points.findLastIndex((p) => (p.type === "record" && p.record.state === "") || p.state === "merged");
      let confirmed = 0;
      let prevCard = null;
      return props.points.map((p, i) => {
        const plan = p.state === "plan";
        const prev = props.points[i - 1];
        const next = props.points[i + 1];
        const rails = [i === 0 && "vrecs__rail--first", plan && "vrecs__rail--plan"];
        if (plan) rails.push(!next ? "vrecs__rail--plan-last" : next.state !== "plan" && "vrecs__rail--plan-then"); // 计划节点之后接着写成的点：点以下画回实线
        else if (!next) rails.push("vrecs__rail--last");
        const common = {
          ...p,
          i,
          fade: 0.35 + 0.65 * (n > 1 ? i / (n - 1) : 1), // 竖线上线段随点越来越深
          live: i === lastLive && !props.closed,
          rails: rails.filter(Boolean),
          gapRow: !plan && i > 0 && (p.gap ?? 0) >= 1 && p.records[0]?.state === "",
          far: !plan && p.records[0]?.state === "" && (p.gap ?? 0) >= FAR,
          newVol: i === 0 || volNoOf(p) !== volNoOf(prev), // 卷换了就写一次卷名
          volText: LINES.volNo(volNoOf(p)), // 和记录的卷名同一种写法（第 N 卷）
        };
        if (p.type === "record") {
          const r = recordView(p.record);
          const card = r.card_name;
          const item = { ...common, r, no: r.pending ? "·" : ++confirmed, nodeKey: r.closes_line ? "end" : "step", newCard: common.newVol || card !== prevCard };
          prevCard = card;
          return item;
        }
        if (plan) return { ...common, planHead: i === 0 || prev.state !== "plan" };
        prevCard = p.node.card?.title ?? null;
        return { ...common, recs: p.records.map(recordView), no: p.state === "merged" ? ++confirmed : "·" };
      });
    });
    const togglePlan = (key) => (openPlan.value = openPlan.value === key ? "" : key);
    return { items, expanded, openPlan, togglePlan, LINES, BEATS, lineVars };
  },
  template: `
    <section v-if="view === 'list'" class="recs" :aria-label="LINES.recordsTitle">
      <template v-for="p in items" :key="p.key">
        <template v-if="p.type === 'record'">
          <div v-if="p.newVol" class="recs__vol">{{ p.volText }}</div>
          <div v-if="p.far" class="recs__gap"><span class="recs__gap-dot"></span>{{ LINES.gap(p.gap) }}</div>
          <div v-if="p.newCard" class="recs__group">{{ p.r.card_name }}</div>
          <div class="rec" :class="{ 'rec--picked': picked === p.i, 'rec--pending': p.r.pending }" :data-rec="p.i">
            <span class="rec__no">{{ p.no }}</span>
            <span class="rec__body">
              <span class="rec__meta">{{ LINES.recordMeta(p.r) }}<span v-if="p.r.pending" class="rec__ai">{{ LINES.aiProposed }}</span></span>
              <span class="rec__text">「{{ p.r.text }}」</span>
              <span v-if="p.r.marks.length" class="rec__rel rec__seeds"><span v-for="(m, k) in p.r.marks" :key="k">{{ m }}</span></span>
              <span v-if="p.r.opened" class="rec__rel">{{ LINES.opened }} <template v-if="readonly">{{ p.r.opened.name }}</template><button v-else type="button" class="lkb" @click="$emit('open-line', p.r.opened.id)">{{ p.r.opened.name }} ›</button></span>
              <span v-for="a in p.r.alsos" :key="a.line_id" class="rec__rel">{{ a.text }} <template v-if="readonly">{{ a.line_name }}</template><button v-else type="button" class="lkb" @click="$emit('open-line', a.line_id)">{{ a.line_name }} ›</button></span>
            </span>
            <template v-if="!readonly">
              <PendingActions v-if="p.r.pending" :novel-id="novelId" :obj-id="p.r.id" @done="$emit('changed')" />
              <RecordOps v-else class="rec__ops" :novel-id="novelId" :record="p.r" @act="(type) => $emit('act', type, p.r)" />
            </template>
          </div>
        </template>
        <template v-else-if="p.state === 'plan'">
          <div v-if="p.planHead" class="recs__group">{{ LINES.planGroup }}</div>
          <div class="rec rec--plan" :class="{ 'rec--pending': p.draft }" :style="lineVars(line.serial)">
            <span class="rec__no">{{ LINES.planTag }}</span>
            <span class="rec__body">
              <span class="rec__meta">{{ LINES.planMeta(p.volText) }}<span v-if="p.draft" class="rec__ai">{{ LINES.aiProposed }}</span></span>
              <span class="rec__text rec__goal">{{ p.node.goal }}</span>
              <span v-if="p.node.change" class="rec__rel">{{ BEATS.field.change }}：{{ p.node.change }}</span>
              <span v-if="p.node.why" class="rec__rel">{{ BEATS.field.why }}：{{ p.node.why }}</span>
              <span v-if="p.node.plant || p.node.closeText" class="rec__rel rec__seeds">
                <span v-if="p.node.plant">{{ BEATS.plant(p.node.plant) }}</span>
                <span v-if="p.node.closeText">{{ BEATS.close(p.node.closeText) }}</span>
              </span>
            </span>
          </div>
        </template>
        <template v-else>
          <div v-if="p.newVol" class="recs__vol">{{ p.volText }}</div>
          <div v-if="p.far" class="recs__gap"><span class="recs__gap-dot"></span>{{ LINES.gap(p.gap) }}</div>
          <div class="rec" :class="{ 'rec--picked': picked === p.i, 'rec--written': p.state === 'written' }" :style="lineVars(line.serial)" :data-rec="p.i">
            <span class="rec__no">{{ p.no }}</span>
            <span class="rec__body">
              <LineNodeBody :novel-id="novelId" :point="p" :open="openPlan === p.key" :readonly="readonly" @toggle="togglePlan(p.key)" @act="(type, r) => $emit('act', type, r)" @changed="$emit('changed')" />
            </span>
          </div>
        </template>
      </template>
    </section>

    <section v-else class="vrecs" :aria-label="LINES.recordsTitle">
      <template v-for="p in items" :key="p.key">
        <div v-if="p.gapRow" class="vrecs__gap" :class="{ 'vrecs__gap--far': p.far }"
             :style="lineVars(line.serial) + 'height:' + Math.min(18 + p.gap * 1.6, 110) + 'px;--fade:' + (p.far ? p.fade * 0.6 : p.fade)">
          <span class="vrecs__lead"></span><span class="vrecs__rail"></span><span class="vrecs__far">{{ p.far ? LINES.gap(p.gap) : '' }}</span>
        </div>
        <div v-if="p.type === 'record'" class="vrecs__row" :style="lineVars(line.serial) + '--fade:' + p.fade">
          <span class="vrecs__lead">
            <span v-if="p.newVol" class="vrecs__vol">{{ LINES.volNo(p.r.vol_no) }}</span>
            <span v-if="p.newCard" class="vrecs__card">{{ p.r.card_name }}</span>
          </span>
          <span class="vrecs__rail" :class="p.rails"><span class="vrecs__dot" :class="['ltrack__node--' + p.nodeKey, { 'vrecs__dot--pending': p.r.pending, 'ltrack__node--live': p.live, 'vrecs__dot--join': p.r.also }]" :style="p.r.also ? p.r.alsoVars : ''"></span></span>
          <div class="vrecs__box" :class="{ 'rec--picked': picked === p.i, 'rec--pending': p.r.pending }" :data-rec="p.i" @click="expanded = expanded === p.i ? -1 : p.i">
            <span class="rec__meta">{{ LINES.recordMeta(p.r) }}<span v-if="p.r.pending" class="rec__ai">{{ LINES.aiProposed }}</span>
              <RecordOps v-if="!p.r.pending && !readonly" class="rec__ops" :novel-id="novelId" :record="p.r" @act="(type) => $emit('act', type, p.r)" />
            </span>
            <span class="rec__text" :class="{ 'rec__text--clip': expanded !== p.i && !p.r.pending }">「{{ p.r.text }}」</span>
            <span v-if="p.r.marks.length" class="rec__rel rec__seeds"><span v-for="(m, k) in p.r.marks" :key="k">{{ m }}</span></span>
            <span v-if="p.r.opened" class="rec__rel">{{ LINES.opened }} <template v-if="readonly">{{ p.r.opened.name }}</template><button v-else type="button" class="lkb" @click.stop="$emit('open-line', p.r.opened.id)">{{ p.r.opened.name }} ›</button></span>
            <span v-for="a in p.r.alsos" :key="a.line_id" class="rec__rel">{{ a.text }} <template v-if="readonly">{{ a.line_name }}</template><button v-else type="button" class="lkb" @click.stop="$emit('open-line', a.line_id)">{{ a.line_name }} ›</button></span>
            <PendingActions v-if="p.r.pending && !readonly" :novel-id="novelId" :obj-id="p.r.id" @done="$emit('changed')" />
          </div>
        </div>
        <div v-else-if="p.state === 'plan'" class="vrecs__row" :style="lineVars(line.serial) + '--fade:1'">
          <span class="vrecs__lead">
            <span v-if="p.newVol" class="vrecs__vol">{{ p.volText }}</span>
            <span class="vrecs__card">{{ LINES.planLead }}</span>
          </span>
          <span class="vrecs__rail" :class="p.rails"><span class="vrecs__dot" :class="p.draft ? 'vrecs__dot--pending' : 'vrecs__dot--plan'"></span></span>
          <div class="vrecs__box vrecs__box--plan" :class="{ 'rec--pending': p.draft }" @click="togglePlan(p.key)">
            <span class="rec__meta">{{ LINES.planMeta(p.volText) }}<span v-if="p.draft" class="rec__ai">{{ LINES.aiProposed }}</span></span>
            <span class="rec__text rec__goal">{{ p.node.goal }}</span>
            <span v-if="p.node.change" class="rec__rel">{{ BEATS.field.change }}：{{ p.node.change }}</span>
            <template v-if="openPlan === p.key">
              <span v-if="p.node.why" class="rec__rel">{{ BEATS.field.why }}：{{ p.node.why }}</span>
              <span v-if="p.node.plant || p.node.closeText" class="rec__rel rec__seeds">
                <span v-if="p.node.plant">{{ BEATS.plant(p.node.plant) }}</span>
                <span v-if="p.node.closeText">{{ BEATS.close(p.node.closeText) }}</span>
              </span>
              <span v-if="p.node.note" class="rec__rel">{{ BEATS.field.note }}：{{ p.node.note }}</span>
            </template>
          </div>
        </div>
        <div v-else class="vrecs__row" :style="lineVars(line.serial) + '--fade:' + p.fade">
          <span class="vrecs__lead">
            <span v-if="p.newVol" class="vrecs__vol">{{ p.volText }}</span>
            <span v-if="p.node.card" class="vrecs__card">{{ p.node.card.title }}</span>
          </span>
          <span class="vrecs__rail" :class="p.rails"><span class="vrecs__dot" :class="p.state === 'written' ? 'vrecs__dot--written' : ['ltrack__node--step', { 'ltrack__node--live': p.live }]"></span></span>
          <div class="vrecs__box" :class="{ 'rec--picked': picked === p.i, 'vrecs__box--written': p.state === 'written' }" :data-rec="p.i">
            <LineNodeBody :novel-id="novelId" :point="p" :open="openPlan === p.key" :readonly="readonly" @toggle="togglePlan(p.key)" @act="(type, r) => $emit('act', type, r)" @changed="$emit('changed')" />
          </div>
        </div>
      </template>
    </section>`,
};
