import { computed, ref, watch } from "vue";
import LineBars from "./lines/LineBars.js";
import LineRail from "./lines/LineRail.js";
import PageToc from "./PageToc.js";
import { cardRoute, volumePath } from "../nodes.js";
import { chapterHeading } from "../chapterInfo.js";

// 故事卡页的目录：第一项是这张卡的名字（点它是卡的纲），下面是这张卡的各章；章号（第几章）只在这张卡里。
// current：正在看的章的 id（没有就是 null）；onCard 是在看卡的纲。卡还没建出来（新故事卡页）时第一项是"新故事卡"，没有章。
export default {
  components: { LineBars, LineRail, PageToc },
  emits: ["open-card", "lines-saved", "update:lib"], // 点卡名：就算地址没变（已经在卡的纲视图），也要从展开的纲收回来
  props: {
    novelId: { type: String, required: true },
    vol: { type: String, required: true },
    card: { type: Object, default: null }, // {id, title}；null 是新故事卡
    // [{id, position, title, hint}]；hint: ''|'writing'|'prepare'|'partial'|'planned'；待写章还没有章页，它的链接回到卡页本身
    chapters: { type: Array, default: () => [] },
    current: { type: String, default: null },
    onCard: Boolean,
    attachedLines: { type: Array, default: () => [] }, // 这张卡挂的线和动作 [{line_id, kind}]
    lib: Boolean, // 线库栏开着；控制台的"＋ 挂一条线"也从外面把它打开（v-model:lib）
  },
  setup(props, { emit }) {
    const HINT = { writing: "写作中", prepare: "准备中", partial: "未写完", planned: "待写" };
    const cardTo = computed(() => (props.card ? cardRoute(props.novelId, props.vol, props.card.id) : ""));
    const rows = computed(() =>
      props.chapters.map((c) => ({
        ...c,
        label: chapterHeading(c.position, c.title),
        hintText: HINT[c.hint] ?? "",
        to: c.id && c.hint !== "planned" ? `${cardTo.value}?chapter=${c.id}` : cardTo.value,
      })),
    );
    // 点最下面的"线库"，这一整栏换成线库；卡还没建出来（新故事卡页）时没有可挂的地方
    const lib = ref(props.lib);
    watch(() => props.lib, (v) => (lib.value = v));
    watch(lib, (v) => emit("update:lib", v));
    const consolePath = computed(
      () => `/novels/${encodeURIComponent(props.novelId)}/volumes/${encodeURIComponent(props.vol)}/cards/${encodeURIComponent(props.card?.id ?? "")}/console`,
    );
    return { lib, consolePath, cardTo, rows, back: computed(() => volumePath(props.novelId, props.vol)) };
  },
  template: `
    <LineRail v-if="lib && card" :novel-id="novelId" mode="card" :selected="attachedLines" :endpoint="consolePath" @close="lib = false" @saved="$emit('lines-saved')" />
    <PageToc v-else label="故事卡目录" icon="card" title="故事卡" :to="cardTo || back" active :back="back">
      <router-link v-if="card" class="toc__row toc__row--card toc__row--forest lit":to="cardTo" :aria-current="onCard ? 'page' : null" @click="$emit('open-card')">
        <span class="toc__dot"></span><span>{{ card.title }}</span>
      </router-link>
      <span v-else class="toc__row toc__row--card toc__row--forest"aria-current="page"><span class="toc__dot"></span><span>新故事卡</span></span>
      <router-link v-for="r in rows" :key="r.id ?? 'new'" class="toc__row toc__row--forest lit" :to="r.to" :aria-current="!onCard && r.id === current ? 'page' : null">
        <span class="toc__dot" :class="{ 'toc__dot--live': r.hint === 'writing' || r.hint === 'prepare', 'toc__dot--empty': r.hint === 'planned' }"></span>
        <span>{{ r.label }}</span>
        <span v-if="r.hintText" class="toc__hint" :class="{ 'toc__hint--idle': r.hint === 'partial' || r.hint === 'planned' }">{{ r.hintText }}</span>
      </router-link>
      <button v-if="card" type="button" class="toc__lib" @click="lib = true"><LineBars />线库</button>
    </PageToc>`,
};
