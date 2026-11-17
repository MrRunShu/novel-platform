import { computed, ref } from "vue";
import Icon from "./Icon.js";
import WorldProgress from "./WorldProgress.js";
import WorldPages from "./WorldPages.js";
import WorldQuotes from "./WorldQuotes.js";
import { relativeTime } from "../format.js";
import { hideRefs, nodePath } from "../nodes.js";

const SHOWN_CHANGES = 3;
const WHO_TEXT = { ai: "AI 改的", user: "你改的" };

// 回到总览时要演"刚补完一站"，所以记住每本书上次看到时完成了哪几站（只在本次页面会话里）
const lastSeen = new Map();

// 三种状态：补完中（进度环 + 三站）、已补完（设定翻页）、还没有设定（台词浮现）
export default {
  components: { Icon, WorldProgress, WorldPages, WorldQuotes },
  props: {
    novelId: { type: String, required: true },
    world: { type: Object, required: true },
    changes: { type: Array, default: () => [] },
  },
  setup(props) {
    const doneIds = computed(() => props.world.steps.filter((s) => s.done).map((s) => s.id));
    const finished = computed(() => props.world.steps.length > 0 && doneIds.value.length === props.world.steps.length);
    const before = lastSeen.get(props.novelId) ?? doneIds.value;
    lastSeen.set(props.novelId, doneIds.value);
    // 刚补到 5/5：先停在环上，环放完再叠化成已补完
    const holding = ref(finished.value && before.length < doneIds.value.length);

    const filled = computed(() => props.world.docs.filter((d) => d.has_content));
    const mode = computed(() => {
      if (finished.value && !holding.value) return filled.value.length ? "pages" : "empty";
      return props.world.empty ? "empty" : "progress";
    });

    const worldHref = "#" + nodePath(props.novelId, "world");
    const recent = computed(() =>
      props.changes.slice(0, SHOWN_CHANGES).map((c) => ({
        key: c.change_id,
        who: c.who,
        text: [hideRefs(c.summary), WHO_TEXT[c.who] ?? c.who, relativeTime(c.time)].filter(Boolean).join(" · "),
      })),
    );

    return { mode, holding, before, filled, worldHref, recent };
  },
  template: `
    <section class="world" aria-label="世界观">
      <div class="panel-head">
        <div class="panel-head__text">
          <span class="panel-head__sub">这个世界是什么样的</span>
          <span class="panel-head__title">世界观</span>
        </div>
        <a class="go-btn" :href="worldHref" aria-label="进入世界观"><Icon name="arrow" /></a>
      </div>

      <div class="world__stage">
        <Transition name="stage">
          <WorldProgress v-if="mode === 'progress'" class="world__pane" :novel-id="novelId" :steps="world.steps" :before="before"
                         @complete="holding = false" />
          <WorldPages v-else-if="mode === 'pages'" class="world__pane" :novel-id="novelId" :docs="filled" />
          <WorldQuotes v-else class="world__pane" :novel-id="novelId" />
        </Transition>
      </div>

      <div v-if="mode === 'empty' || (mode === 'pages' && recent.length)" class="world__foot">
        <span v-if="mode === 'empty'" class="world__stat">还没有设定，点任意一句开始补完</span>
        <template v-else-if="mode === 'pages' && recent.length">
          <span class="world__changes-label">最近改动</span>
          <span v-for="c in recent" :key="c.key" class="chip" :class="c.who === 'ai' ? 'chip--ai' : 'chip--mine'" :title="c.text">{{ c.text }}</span>
        </template>
      </div>
    </section>`,
};
