import { ref } from "vue";
import { createPicker } from "../worldQuotes.js";
import { nodePath } from "../nodes.js";
import { setPendingIdea } from "../pendingIdea.js";

// 台词云：卡不高，同时浮现 4 句，左右两列各 2 句、错开半格。两列各占 46% 宽、互不相交，同列上下间距大于两行字高加浮动位移，
// 所以怎么错相都不会叠；字号档按 k%3 轮流（20/17/15），每句 24 秒一轮，相位均匀错开。每句每轮开头从 60 句里随机换一句。
const COUNT = 4;
const TIERS = ["l", "m", "s"];
const RECENT_KEEP = 20;
// [列 0|1, top 百分比]
const CELLS = [[0, 0], [1, 18], [0, 48], [1, 66]];

const SLOTS = CELLS.map(([col, top], k) => ({
  tier: TIERS[k % 3],
  left: col * 52 + (k % 3) * 1.5,
  top,
  delay: -k * (24 / COUNT),
}));

export default {
  props: { novelId: { type: String, required: true } },
  setup(props) {
    const pick = createPicker(RECENT_KEEP);
    const lines = ref([]);
    SLOTS.forEach(() => lines.value.push(pick(lines.value)));

    // 一轮演完时这一句是透明的，此刻换词看不见
    function next(i) {
      lines.value[i] = pick(lines.value);
    }
    const slotStyle = (s) => ({ left: `${s.left}%`, top: `${s.top}%`, animationDelay: `${s.delay}s` });
    const bring = (i) => setPendingIdea(props.novelId, lines.value[i]);
    return { SLOTS, lines, next, bring, slotStyle, href: "#" + nodePath(props.novelId, "world") };
  },
  template: `
    <div class="quotes">
      <div class="glow glow--a"></div><div class="glow glow--b"></div>
      <div class="quotes__field">
        <a v-for="(s, i) in SLOTS" :key="i" class="quotes__line" :class="'quotes__line--' + s.tier" :style="slotStyle(s)"
           :href="href" @click="bring(i)" @animationiteration="next(i)">{{ lines[i] }}</a>
      </div>
    </div>`,
};
