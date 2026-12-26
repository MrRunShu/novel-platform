import LineRole from "./LineRole.js";
import PendingActions from "../PendingActions.js";
import { LINES } from "../../labels.js";

// 待确认的东西一行一条，后面是采纳 / 拒绝：卡页控制台的新线候选和章页下方的待确认条共用。
// items 是后端 pending_items 的形状 {id, kind: line | record | setting, name, tag, text, note}；id 全书唯一，采纳拒绝只认它（PendingActions）。
// 新线候选行的"作用"可以就地改（LineRole，采纳前改线本身的作用）。
// kinds 给了就在每行名字前标出是哪一种。compact 把每条压成一行（作用只留一行，鼠标放上去看全文）：控制台详情区只有 200 高，装不下展开的几条。
export default {
  components: { LineRole, PendingActions },
  props: {
    novelId: { type: String, required: true },
    items: { type: Array, required: true },
    kinds: { type: Object, default: null },
    compact: Boolean,
    offEnd: Boolean, // 新线候选旁标一句"这章没有停在章末，候选可能来自越界内容"（章页给）
  },
  emits: ["done"],
  setup: () => ({ L: LINES.chapterPending }),
  template: `
    <div class="pitems" :class="{ 'pitems--compact': compact }">
      <div v-for="i in items" :key="i.id" class="pitem">
        <span class="pitem__main">
          <span class="pitem__head">
            <span v-if="kinds" class="pitem__kind">{{ kinds[i.kind] }}</span>
            <span class="serif pitem__name">{{ i.name }}</span>
            <span v-if="i.tag" class="pitem__tag">{{ i.tag }}</span>
            <span v-if="offEnd && i.kind === 'line'" class="pitem__off">{{ L.offEnd }}</span>
          </span>
          <LineRole v-if="i.kind === 'line'" class="pitem__role" :novel-id="novelId" :line-id="i.id" :value="i.text" @saved="$emit('done', { verb: 'edit' })" />
          <span v-else-if="i.text" class="pitem__text" :title="compact ? i.text : null" :class="{ 'pitem__text--quote': i.kind === 'record' }">{{ i.kind === 'record' ? '「' + i.text + '」' : i.text }}</span>
          <span v-if="i.note" class="pitem__note">{{ i.note }}</span>
        </span>
        <PendingActions :novel-id="novelId" :obj-id="i.id" @done="$emit('done', $event)" />
      </div>
    </div>`,
};
