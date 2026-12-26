import { ResultMark } from "../ui/index.js";
import { itemText } from "./book.js";
import { useWorld } from "./context.js";
import ItemDecide from "./ItemDecide.js";
import { CHANGE } from "./labels.js";

// 一排小胶囊：自己写的能力，或者身上的状态（有利 ↑、不利 ↓，不只靠颜色）。点一颗看它怎么变的。
export default {
  components: { ItemDecide, ResultMark },
  props: { items: { type: Array, required: true }, states: Boolean },
  setup: () => ({ ...useWorld(), itemText, CHANGE }),
  template: `
    <div class="wp-ones">
      <template v-for="x in items" :key="x.id"><button type="button" class="wp-pillb" :class="states && ['wp-cd', x.good ? 'wp-good' : 'wp-bad']" :data-track="'item:' + x.id"
              :disabled="readonly" :title="CHANGE.markTip" @click="openChanges('item:' + x.id)">
        <ResultMark v-if="states" :kind="x.good ? 'up' : 'down'" /><span class="wp-pilln">{{ itemText(x) }}</span>
        <span v-if="x.changes || x.proposal" class="wp-mark" :class="{ 'wp-aim': x.proposal }">{{ x.proposal ? CHANGE.proposed : CHANGE.mark(x.changes) }}</span></button>
        <ItemDecide v-if="x.proposal" :proposal="x.proposal" /></template></div>`,
};
