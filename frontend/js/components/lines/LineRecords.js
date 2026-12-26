import { computed, ref } from "vue";
import PendingActions from "../PendingActions.js";
import RecordOps from "./RecordOps.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

const FAR = 10; // 隔了这么多章以上才写"隔了 N 章"

// 一条线的记录，两种画法共用：列表（卷名写一次，按故事卡分组）和竖线（串在一条竖线上，线上浅下深）。
// 悬停露"去那一章"和"⋯"（RecordOps），待确认的换成采纳 / 拒绝；埋下、收了什么和汇流、开启新线的去向写在记录下面，点一下跳过去。
// 列表里卷换了就写一次卷名。
export default {
  components: { PendingActions, RecordOps },
  props: {
    novelId: { type: String, required: true },
    line: { type: Object, required: true }, // GET /lines/{id}
    view: { type: String, required: true }, // list | line
    picked: { type: Number, default: -1 }, // 记录的下标
    closed: Boolean, // 这条线已收：没有"最新一条在呼吸"
    serials: { type: Object, default: () => ({}) }, // 线 id -> 颜色序号：汇流的拼色点要另一条线的颜色
  },
  emits: ["act", "open-line", "changed"],
  setup(props) {
    const expanded = ref(-1); // 竖线里点开看全文的那一条记录（下标）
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
    const items = computed(() => {
      const { records } = props.line;
      const n = records.length;
      const anyVolume = records.some((x) => x.volume_id); // 书里没有卷时不写"在哪一卷"这一行
      const lastLive = records.findLastIndex((r) => r.state === "");
      let confirmed = 0;
      return records.map((record, i) => {
        const r = recordView(record);
        const prev = records[i - 1];
        const gap = r.pending ? 0 : (r.gap ?? 0);
        const newVol = anyVolume && (!prev || record.volume_id !== prev.volume_id); // 卷换了（进卷、出卷也算）
        return {
          key: r.id, r, i, gap, newVol,
          newCard: !prev || newVol || record.card_name !== prev.card_name,
          no: r.pending ? "·" : ++confirmed,
          nodeKey: r.closes_line ? "end" : "step",
          fade: 0.35 + 0.65 * (n > 1 ? i / (n - 1) : 1), // 竖线上线段随记录越来越深
          live: i === lastLive && !props.closed,
          rails: [i === 0 && "vrecs__rail--first", i === n - 1 && "vrecs__rail--last"].filter(Boolean),
          gapRow: i > 0 && gap >= 1,
          far: gap >= FAR,
        };
      });
    });
    return { items, expanded, LINES, lineVars };
  },
  template: `
    <section v-if="view === 'list'" class="recs" :aria-label="LINES.recordsTitle">
      <template v-for="p in items" :key="p.key">
        <div v-if="p.newVol" class="recs__vol">{{ p.r.volume_id ? (p.r.volume_name || LINES.unnamedVolume) : LINES.noVolume }}</div>
        <div v-if="p.far" class="recs__gap"><span class="recs__gap-dot"></span>{{ LINES.gap(p.gap) }}</div>
        <div v-if="p.newCard" class="recs__group">{{ p.r.card_name }}</div>
        <div class="rec" :class="{ 'rec--picked': picked === p.i, 'rec--pending': p.r.pending }" :data-rec="p.i">
          <span class="rec__no">{{ p.no }}</span>
          <span class="rec__body">
            <span class="rec__meta">{{ LINES.recordMeta(p.r) }}<span v-if="p.r.pending" class="rec__ai">{{ LINES.aiProposed }}</span></span>
            <span class="rec__text">「{{ p.r.text }}」</span>
            <span v-if="p.r.marks.length" class="rec__rel rec__seeds"><span v-for="(m, k) in p.r.marks" :key="k">{{ m }}</span></span>
            <span v-if="p.r.opened" class="rec__rel">{{ LINES.opened }} <button type="button" class="lkb" @click="$emit('open-line', p.r.opened.id)">{{ p.r.opened.name }} ›</button></span>
            <span v-for="a in p.r.alsos" :key="a.line_id" class="rec__rel">{{ a.text }} <button type="button" class="lkb" @click="$emit('open-line', a.line_id)">{{ a.line_name }} ›</button></span>
          </span>
          <PendingActions v-if="p.r.pending" :novel-id="novelId" :obj-id="p.r.id" @done="$emit('changed')" />
          <RecordOps v-else class="rec__ops" :novel-id="novelId" :record="p.r" @act="(type) => $emit('act', type, p.r)" />
        </div>
      </template>
    </section>

    <section v-else class="vrecs" :aria-label="LINES.recordsTitle">
      <template v-for="p in items" :key="p.key">
        <div v-if="p.gapRow" class="vrecs__gap" :class="{ 'vrecs__gap--far': p.far }"
             :style="lineVars(line.serial) + 'height:' + Math.min(18 + p.gap * 1.6, 110) + 'px;--fade:' + (p.far ? p.fade * 0.6 : p.fade)">
          <span class="vrecs__lead"></span><span class="vrecs__rail"></span><span class="vrecs__far">{{ p.far ? LINES.gap(p.gap) : '' }}</span>
        </div>
        <div class="vrecs__row" :style="lineVars(line.serial) + '--fade:' + p.fade">
          <span class="vrecs__lead">
            <span v-if="p.newVol" class="vrecs__vol">{{ p.r.volume_id ? (p.r.volume_name || LINES.unnamedVolume) : LINES.noVolume }}</span>
            <span v-if="p.newCard" class="vrecs__card">{{ p.r.card_name }}</span>
          </span>
          <span class="vrecs__rail" :class="p.rails"><span class="vrecs__dot" :class="['ltrack__node--' + p.nodeKey, { 'vrecs__dot--pending': p.r.pending, 'ltrack__node--live': p.live, 'vrecs__dot--join': p.r.also }]" :style="p.r.also ? p.r.alsoVars : ''"></span></span>
          <div class="vrecs__box" :class="{ 'rec--picked': picked === p.i, 'rec--pending': p.r.pending }" :data-rec="p.i" @click="expanded = expanded === p.i ? -1 : p.i">
            <span class="rec__meta">{{ LINES.recordMeta(p.r) }}<span v-if="p.r.pending" class="rec__ai">{{ LINES.aiProposed }}</span>
              <RecordOps v-if="!p.r.pending" class="rec__ops" :novel-id="novelId" :record="p.r" @act="(type) => $emit('act', type, p.r)" />
            </span>
            <span class="rec__text" :class="{ 'rec__text--clip': expanded !== p.i && !p.r.pending }">「{{ p.r.text }}」</span>
            <span v-if="p.r.marks.length" class="rec__rel rec__seeds"><span v-for="(m, k) in p.r.marks" :key="k">{{ m }}</span></span>
            <span v-if="p.r.opened" class="rec__rel">{{ LINES.opened }} <button type="button" class="lkb" @click.stop="$emit('open-line', p.r.opened.id)">{{ p.r.opened.name }} ›</button></span>
            <span v-for="a in p.r.alsos" :key="a.line_id" class="rec__rel">{{ a.text }} <button type="button" class="lkb" @click.stop="$emit('open-line', a.line_id)">{{ a.line_name }} ›</button></span>
            <PendingActions v-if="p.r.pending" :novel-id="novelId" :obj-id="p.r.id" @done="$emit('changed')" />
          </div>
        </div>
      </template>
    </section>`,
};
