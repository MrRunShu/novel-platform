import { reactive } from "vue";
import Icon from "./Icon.js";

// 聊天里回答过的卡折成的细行（行的整理见 flowRows.js）。整行点击原地展开问与答（确认卡展开的是卡上的说明）。
// 展开状态按行的 key 记在这里，行随消息列表重画也不会收回去。
export default {
  components: { Icon },
  props: { rows: { type: Array, required: true } },
  setup() {
    const open = reactive({});
    const toggle = (row) => (open[row.key] = !open[row.key]);
    return { open, toggle };
  },
  template: `
    <div class="trail" role="list" aria-label="回答记录">
      <div v-for="r in rows" :key="r.key" class="trail__item" role="listitem">
        <button type="button" class="trail__row trail__row--btn" :aria-expanded="!!open[r.key]" @click="toggle(r)">
          <span class="trail__dot" :class="'trail__dot--' + r.state">{{ r.state === 'skip' ? '' : '✓' }}</span>
          <span class="trail__text"><span v-if="r.no" class="trail__no">{{ r.no }}</span><span class="trail__name">{{ r.title }}</span><span v-if="r.summary" class="trail__rest"> · {{ r.summary }}</span></span>
          <span class="trail__chev" :class="{ 'trail__chev--open': open[r.key] }" aria-hidden="true"><Icon name="down" :size="14" :stroke="2" /></span>
        </button>
        <div v-if="open[r.key]" class="trail__body" :class="'trail__body--' + r.state">
          <span v-for="(a, k) in r.qa" :key="k"><template v-if="a.q"><span class="trail__q">{{ a.q }}</span><br></template><span>{{ a.a }}</span></span>
        </div>
      </div>
    </div>`,
};
