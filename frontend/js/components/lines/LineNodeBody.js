import PendingActions from "../PendingActions.js";
import RecordOps from "./RecordOps.js";
import { BEATS, LINES } from "../../labels.js";

// 线页面上一个写完待并入／已并入的节点里面的内容（LineRecords 的列表和竖线两种画法共用）：
// 头一行卷和卡（待并入加一句状态），下面是它在这条线上的记录原文（待确认的淡金底、带采纳 / 拒绝，已确认的带"去那一章""⋯"），
// 最后「计划原文 ›」点开才看节拍的计划（细节默认折叠）。外框、竖线上的点由外层画。
export default {
  components: { PendingActions, RecordOps },
  props: {
    novelId: { type: String, required: true },
    point: { type: Object, required: true }, // LineRecords 里节点那一项：state、node、volText、recs（带 pending、marks 的记录）
    open: Boolean, // 计划原文展开着
    readonly: Boolean,
  },
  emits: ["toggle", "act", "changed"],
  setup() {
    return { BEATS, LINES };
  },
  template: `
    <span class="rec__meta">{{ point.volText }}<template v-if="point.node.card"> · {{ point.node.card.title }}</template><span v-if="point.state === 'written'" class="rec__state">{{ LINES.nodeWritten }}</span></span>
    <span v-for="r in point.recs" :key="r.id" class="rec__part" :class="{ 'rec--pending': r.pending }">
      <span class="rec__body">
        <span class="rec__text">「{{ r.text }}」</span>
        <span v-if="r.pending" class="rec__ai">{{ LINES.aiProposed }}</span>
        <span v-if="r.marks.length" class="rec__rel rec__seeds"><span v-for="(m, k) in r.marks" :key="k">{{ m }}</span></span>
      </span>
      <template v-if="!readonly">
        <PendingActions v-if="r.pending" :novel-id="novelId" :obj-id="r.id" @done="$emit('changed')" />
        <RecordOps v-else class="rec__ops" :novel-id="novelId" :record="r" @act="(type) => $emit('act', type, r)" />
      </template>
    </span>
    <button type="button" class="lkb rec__plan-toggle" :aria-expanded="open" @click.stop="$emit('toggle')">{{ LINES.planOriginal }} ›</button>
    <template v-if="open">
      <span class="rec__rel">{{ BEATS.field.goal }}：{{ point.node.goal }}</span>
      <span v-if="point.node.change" class="rec__rel">{{ BEATS.field.change }}：{{ point.node.change }}</span>
      <span v-if="point.node.why" class="rec__rel">{{ BEATS.field.why }}：{{ point.node.why }}</span>
      <span v-if="point.node.plant || point.node.closeText" class="rec__rel rec__seeds">
        <span v-if="point.node.plant">{{ BEATS.plant(point.node.plant) }}</span>
        <span v-if="point.node.closeText">{{ BEATS.close(point.node.closeText) }}</span>
      </span>
      <span v-if="point.node.note" class="rec__rel">{{ BEATS.field.note }}：{{ point.node.note }}</span>
    </template>`,
};
