import { computed, ref } from "vue";
import PendingActions from "../PendingActions.js";
import RecordOps from "./RecordOps.js";
import { BEATS, lineKindKey, LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

const FAR = 10; // 隔了这么多章以上才写"隔了 N 章"

// 一条线的记录，两种画法共用一份数据：列表（卷名写一次，按故事卡分组）和竖线（同一批记录串在一条竖线上，线上浅下深）。
// 悬停露"去那一章"和"⋯"（RecordOps），待确认的换成采纳 / 拒绝；汇流、开启新线的去向写在记录下面，点一下跳过去。
// 计划节点（和看稿时的草稿节点）接在记录后面，两种画法都有：竖线从最后一条记录连续接下去，画成线色虚线；readonly 时不放任何操作。
export default {
  components: { PendingActions, RecordOps },
  props: {
    novelId: { type: String, required: true },
    line: { type: Object, required: true }, // GET /lines/{id}
    planned: { type: Array, default: () => [] }, // LineDetail 的 planNodes：已确认的计划节点在前、草稿在后
    readonly: Boolean,
    view: { type: String, required: true }, // list | line
    picked: { type: Number, default: -1 },
    closed: Boolean, // 这条线已收：没有"最新一条在呼吸"
    serials: { type: Object, default: () => ({}) }, // 线 id -> 颜色序号：汇流的拼色点要另一条线的颜色
  },
  emits: ["act", "open-line", "changed"],
  setup(props) {
    const expanded = ref(-1); // 竖线里点开看全文的那一条
    const openPlan = ref(""); // 竖线里点开看理由、伏笔、备注的那个计划节点（key）
    const recs = computed(() => {
      const opens = new Map(props.line.opens.map((o) => [o.record_id, o]));
      const last = props.line.records.length - 1;
      let confirmed = 0;
      return props.line.records.map((r, i) => {
        const prev = props.line.records[i - 1];
        const pending = r.state !== "";
        const opened = opens.get(r.id) ?? null;
        // 开启新线时新线上也记了这一处：只写"开启了 X"，不再重复一句"同时属于 X"
        const mine = r.entries.find((e) => e.line_id === props.line.id);
        // 和别的线的关系：这一行或那一行标了相撞／汇流就写它，都没标只是"同时属于"（AI 写完后把一段原文记在几条线上就是这种）
        const alsos = r.also_in
          .filter((e) => e.line_id !== opened?.id)
          .map((e) => ({ ...e, text: LINES.relationText[e.relation || mine?.relation || ""] }));
        const also = alsos[0] ?? null;
        return {
          ...r,
          i,
          pending,
          no: pending ? "·" : ++confirmed,
          kindKey: lineKindKey(r.kind),
          newVol: i === 0,
          newCard: i === 0 || r.card_name !== prev.card_name,
          far: !pending && (r.gap ?? 0) >= FAR,
          opened,
          also,
          alsos,
          // 收束要写清收这条线还是收哪笔伏笔
          kind_text: r.kind === "收束" ? LINES.closeKind(mine?.closes_seed) : r.kind,
          alsoVars: also ? lineVars(otherSerial(also.line_id), "o") : "",
          // 竖线上线段随记录越来越深
          fade: 0.35 + 0.65 * (last > 0 ? i / last : 1),
          // 后面还接着计划节点时最后一条也画满，竖线才不断
          rail: i === 0 ? "first" : i === last && !props.planned.length ? "last" : "mid",
        };
      });
    });
    // 计划节点：每卷第一个写卷名；竖线最后一个只画到点为止，没有记录时第一个从点开始
    const plans = computed(() =>
      props.planned.map((p, i) => ({
        ...p,
        volText: LINES.volNo(p.volume.position), // 和记录的卷名同一种写法（第 N 卷）
        newVol: i === 0 || p.volume.id !== props.planned[i - 1].volume.id,
        rails: [
          i === 0 && !props.line.records.length && "vrecs__rail--first",
          i === props.planned.length - 1 && "vrecs__rail--plan-last",
        ].filter(Boolean),
      })),
    );
    const otherSerial = (id) => props.serials[id] ?? 1;
    const lastLive = computed(() => props.line.records.findLastIndex((r) => r.state === ""));
    return { recs, plans, expanded, openPlan, lastLive, LINES, BEATS, lineVars };
  },
  template: `
    <section v-if="view === 'list'" class="recs" :aria-label="LINES.recordsTitle">
      <template v-for="r in recs" :key="r.id">
        <div v-if="r.newVol" class="recs__vol">{{ LINES.volNo(r.vol_no) }}</div>
        <div v-if="r.far" class="recs__gap"><span class="recs__gap-dot"></span>{{ LINES.gap(r.gap) }}</div>
        <div v-if="r.newCard" class="recs__group">{{ r.card_name }}</div>
        <div class="rec" :class="{ 'rec--picked': picked === r.i, 'rec--pending': r.pending }" :data-rec="r.i">
          <span class="rec__no">{{ r.no }}</span>
          <span class="rec__body">
            <span class="rec__meta">{{ LINES.recordMeta(r) }}<span v-if="r.pending" class="rec__ai">{{ LINES.aiProposed }}</span></span>
            <span class="rec__text">「{{ r.text }}」</span>
            <span v-if="r.opened" class="rec__rel">{{ LINES.opened }} <template v-if="readonly">{{ r.opened.name }}</template><button v-else type="button" class="lkb" @click="$emit('open-line', r.opened.id)">{{ r.opened.name }} ›</button></span>
            <span v-for="a in r.alsos" :key="a.line_id" class="rec__rel">{{ a.text }} <template v-if="readonly">{{ a.line_name }}</template><button v-else type="button" class="lkb" @click="$emit('open-line', a.line_id)">{{ a.line_name }} ›</button></span>
          </span>
          <template v-if="!readonly">
            <PendingActions v-if="r.pending" :novel-id="novelId" :obj-id="r.id" @done="$emit('changed')" />
            <RecordOps v-else class="rec__ops" :novel-id="novelId" :record="r" @act="(type) => $emit('act', type, r)" />
          </template>
        </div>
      </template>
      <template v-if="plans.length">
        <div class="recs__group">{{ LINES.planGroup }}</div>
        <div v-for="p in plans" :key="p.key" class="rec rec--plan" :class="{ 'rec--pending': p.draft }" :style="lineVars(line.serial)">
          <span class="rec__no">{{ LINES.planTag }}</span>
          <span class="rec__body">
            <span class="rec__meta">{{ LINES.planMeta(p.volText, p.kind) }}<span v-if="p.draft" class="rec__ai">{{ LINES.aiProposed }}</span></span>
            <span class="rec__text rec__goal">{{ p.goal }}</span>
            <span v-if="p.change" class="rec__rel">{{ BEATS.field.change }}：{{ p.change }}</span>
            <span v-if="p.why" class="rec__rel">{{ BEATS.field.why }}：{{ p.why }}</span>
            <span v-if="p.plant || p.closeText" class="rec__rel rec__seeds">
              <span v-if="p.plant">{{ BEATS.plant(p.plant) }}</span>
              <span v-if="p.closeText">{{ BEATS.close(p.closeText) }}</span>
            </span>
          </span>
        </div>
      </template>
    </section>

    <section v-else class="vrecs" :aria-label="LINES.recordsTitle">
      <template v-for="r in recs" :key="r.id">
        <div v-if="r.i > 0 && (r.gap ?? 0) >= 1" class="vrecs__gap" :class="{ 'vrecs__gap--far': r.far }"
             :style="{ height: Math.min(18 + r.gap * 1.6, 110) + 'px', '--fade': r.far ? r.fade * 0.6 : r.fade }">
          <span class="vrecs__lead"></span><span class="vrecs__rail"></span><span class="vrecs__far">{{ r.far ? LINES.gap(r.gap) : '' }}</span>
        </div>
        <div class="vrecs__row" :style="lineVars(line.serial) + '--fade:' + r.fade">
          <span class="vrecs__lead">
            <span v-if="r.newVol" class="vrecs__vol">{{ LINES.volNo(r.vol_no) }}</span>
            <span v-if="r.newCard" class="vrecs__card">{{ r.card_name }}</span>
          </span>
          <span class="vrecs__rail" :class="'vrecs__rail--' + r.rail"><span class="vrecs__dot" :class="['ltrack__node--' + r.kindKey, { 'vrecs__dot--pending': r.pending, 'ltrack__node--live': r.i === lastLive && !closed, 'vrecs__dot--join': r.also }]" :style="r.also ? r.alsoVars : ''"></span></span>
          <div class="vrecs__box" :class="{ 'rec--picked': picked === r.i, 'rec--pending': r.pending }" :data-rec="r.i" @click="expanded = expanded === r.i ? -1 : r.i">
            <span class="rec__meta">{{ LINES.recordMeta(r) }}<span v-if="r.pending" class="rec__ai">{{ LINES.aiProposed }}</span>
              <RecordOps v-if="!r.pending && !readonly" class="rec__ops" :novel-id="novelId" :record="r" @act="(type) => $emit('act', type, r)" />
            </span>
            <span class="rec__text" :class="{ 'rec__text--clip': expanded !== r.i && !r.pending }">「{{ r.text }}」</span>
            <span v-if="r.opened" class="rec__rel">{{ LINES.opened }} <template v-if="readonly">{{ r.opened.name }}</template><button v-else type="button" class="lkb" @click.stop="$emit('open-line', r.opened.id)">{{ r.opened.name }} ›</button></span>
            <span v-for="a in r.alsos" :key="a.line_id" class="rec__rel">{{ a.text }} <template v-if="readonly">{{ a.line_name }}</template><button v-else type="button" class="lkb" @click.stop="$emit('open-line', a.line_id)">{{ a.line_name }} ›</button></span>
            <PendingActions v-if="r.pending && !readonly" :novel-id="novelId" :obj-id="r.id" @done="$emit('changed')" />
          </div>
        </div>
      </template>
      <div v-for="p in plans" :key="p.key" class="vrecs__row" :style="lineVars(line.serial) + '--fade:1'">
        <span class="vrecs__lead">
          <span v-if="p.newVol" class="vrecs__vol">{{ p.volText }}</span>
          <span class="vrecs__card">{{ LINES.planLead }}</span>
        </span>
        <span class="vrecs__rail vrecs__rail--plan" :class="p.rails"><span class="vrecs__dot" :class="p.draft ? 'vrecs__dot--pending' : 'vrecs__dot--plan'"></span></span>
        <div class="vrecs__box vrecs__box--plan" :class="{ 'rec--pending': p.draft }" @click="openPlan = openPlan === p.key ? '' : p.key">
          <span class="rec__meta">{{ LINES.planMeta(p.volText, p.kind) }}<span v-if="p.draft" class="rec__ai">{{ LINES.aiProposed }}</span></span>
          <span class="rec__text rec__goal">{{ p.goal }}</span>
          <span v-if="p.change" class="rec__rel">{{ BEATS.field.change }}：{{ p.change }}</span>
          <template v-if="openPlan === p.key">
            <span v-if="p.why" class="rec__rel">{{ BEATS.field.why }}：{{ p.why }}</span>
            <span v-if="p.plant || p.closeText" class="rec__rel rec__seeds">
              <span v-if="p.plant">{{ BEATS.plant(p.plant) }}</span>
              <span v-if="p.closeText">{{ BEATS.close(p.closeText) }}</span>
            </span>
            <span v-if="p.note" class="rec__rel">{{ BEATS.field.note }}：{{ p.note }}</span>
          </template>
        </div>
      </div>
    </section>`,
};
