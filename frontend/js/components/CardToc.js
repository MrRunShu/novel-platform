import { computed } from "vue";
import PageToc from "./PageToc.js";
import { cardRoute, volumePath } from "../nodes.js";
import { chapterHeading } from "../chapterInfo.js";

// 故事卡页的目录：第一项是这张卡的名字（点它是卡的纲），下面是这张卡的各章；章号只在这张卡里。
// current：'card' 或当前章号。卡还没建出来（新故事卡页）时第一项是"新故事卡"，没有章。
export default {
  components: { PageToc },
  emits: ["open-card"], // 点卡名：就算地址没变（已经在卡的纲视图），也要从展开的纲收回来
  props: {
    novelId: { type: String, required: true },
    vol: { type: String, required: true },
    card: { type: Object, default: null }, // {id, title}；null 是新故事卡
    chapters: { type: Array, default: () => [] }, // [{no, title, hint: ''|'writing'|'prepare'|'partial'}]
    current: { type: [String, Number], default: "card" },
  },
  setup(props) {
    const HINT = { writing: "写作中", prepare: "准备中", partial: "未写完" };
    const cardTo = computed(() => (props.card ? cardRoute(props.novelId, props.vol, props.card.id) : ""));
    const rows = computed(() =>
      props.chapters.map((c) => ({
        ...c,
        label: chapterHeading(c.no, c.title),
        hintText: HINT[c.hint] ?? "",
        to: `${cardTo.value}?chapter=${c.no}`,
      })),
    );
    return { cardTo, rows, back: computed(() => volumePath(props.novelId, props.vol)) };
  },
  template: `
    <PageToc label="故事卡目录" icon="card" title="故事卡" :to="cardTo || back" active :back="back">
      <router-link v-if="card" class="toc__row toc__row--card lit" :to="cardTo" :aria-current="current === 'card' ? 'page' : null" @click="$emit('open-card')">
        <span class="toc__dot"></span><span>{{ card.title }}</span>
      </router-link>
      <span v-else class="toc__row toc__row--card" aria-current="page"><span class="toc__dot"></span><span>新故事卡</span></span>
      <router-link v-for="r in rows" :key="r.no" class="toc__row lit" :to="r.to" :aria-current="String(current) === String(r.no) ? 'page' : null">
        <span class="toc__dot" :class="{ 'toc__dot--live': r.hint === 'writing' || r.hint === 'prepare' }"></span>
        <span>{{ r.label }}</span>
        <span v-if="r.hintText" class="toc__hint" :class="{ 'toc__hint--idle': r.hint === 'partial' }">{{ r.hintText }}</span>
      </router-link>
    </PageToc>`,
};
