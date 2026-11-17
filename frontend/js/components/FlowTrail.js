import { reactive } from "vue";
import Icon from "./Icon.js";

// 聊天里"回答过就过去了"的东西折成的细行（行的整理见 flowRows.js）：补完的每一站一条，另有确认卡、起名卡、聊天 agent 的问题卡各一条。
// 整行点击原地展开问与答（确认卡展开的是卡上的说明）。只有相邻的站行（linked）之间才有串联线。
// "AI 正在写"那一行不能展开。展开状态按行的 key 记在这里，行随消息列表重画也不会收回去。
export default {
  components: { Icon },
  props: { rows: { type: Array, required: true } },
  setup() {
    const open = reactive({});
    const toggle = (row) => (open[row.key] = !open[row.key]);
    return { open, toggle };
  },
  template: `
    <div class="trail" role="list" aria-label="补完记录">
      <div v-for="(r, i) in rows" :key="r.key" class="trail__item" role="listitem">
        <span v-if="r.linked && rows[i + 1]?.linked" class="trail__line" :class="{ 'trail__line--later': rows[i + 1].state === 'writing' }" aria-hidden="true"></span>
        <div v-if="r.state === 'writing'" class="trail__row">
          <span class="trail__dot trail__dot--writing"></span>
          <span class="trail__text"><span v-if="r.no" class="trail__no">{{ r.no }}</span><span class="trail__name trail__name--live">{{ r.title }}</span><span class="trail__dots" aria-hidden="true"><i></i><i></i><i></i></span></span>
        </div>
        <template v-else>
          <button type="button" class="trail__row trail__row--btn" :aria-expanded="!!open[r.key]" @click="toggle(r)">
            <span class="trail__dot" :class="'trail__dot--' + r.state">{{ r.state === 'skip' ? '' : '✓' }}</span>
            <span class="trail__text"><span v-if="r.no" class="trail__no">{{ r.no }}</span><span class="trail__name">{{ r.title }}</span><span v-if="r.summary" class="trail__rest"> · {{ r.summary }}</span></span>
            <span class="trail__chev" :class="{ 'trail__chev--open': open[r.key] }" aria-hidden="true"><Icon name="down" :size="14" :stroke="2" /></span>
          </button>
          <div v-if="open[r.key]" class="trail__body">
            <span v-for="(a, k) in r.qa" :key="k"><template v-if="a.q"><span class="trail__q">{{ a.q }}</span><br></template><span>{{ a.a }}</span></span>
          </div>
        </template>
      </div>
    </div>`,
};
