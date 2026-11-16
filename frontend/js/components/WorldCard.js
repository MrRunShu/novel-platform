import { computed } from "vue";
import Icon from "./Icon.js";
import { relativeTime } from "../format.js";
import { groupByCategory, hideRefs, nodePath, objectRef } from "../nodes.js";

const CIRCUMFERENCE = 351.9; // 2π × 半径 56（画布圆环的 viewBox 132 里半径是 56）
const SHOWN_CHANGES = 3;
const WHO_TEXT = { ai: "AI 改的", user: "你改的" };

// 补完中：进度环 + 站清单；补完后：设定一览 + 最近改动。两种状态由后端的站点完成情况决定
export default {
  components: { Icon },
  props: {
    novelId: { type: String, required: true },
    world: { type: Object, required: true },
    changes: { type: Array, default: () => [] },
  },
  setup(props) {
    const steps = computed(() => props.world.steps);
    const doneCount = computed(() => steps.value.filter((s) => s.done).length);
    const finished = computed(() => steps.value.length > 0 && doneCount.value === steps.value.length);
    const currentId = computed(() => steps.value.find((s) => !s.done)?.id);
    const stepState = (s) => (s.done ? "done" : s.id === currentId.value ? "current" : "later");
    const dash = computed(() => `${(doneCount.value / (steps.value.length || 1)) * CIRCUMFERENCE} ${CIRCUMFERENCE}`);

    const filled = computed(() => props.world.docs.filter((d) => d.has_content).length);

    const groups = computed(() => groupByCategory(props.world.docs));

    const docHref = (d) => "#" + nodePath(props.novelId, objectRef(d.kind, d.id));
    const worldHref = "#" + nodePath(props.novelId, "world");

    const recent = computed(() =>
      props.changes.slice(0, SHOWN_CHANGES).map((c) => ({
        key: c.change_id,
        who: c.who,
        text: [hideRefs(c.summary), WHO_TEXT[c.who] ?? c.who, relativeTime(c.time)].filter(Boolean).join(" · "),
      })),
    );

    return { steps, doneCount, finished, stepState, dash, filled, groups, docHref, worldHref, recent };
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

      <div v-if="!finished" class="world__progress">
        <div class="ring">
          <div class="ring__dial">
            <svg width="84" height="84" viewBox="0 0 132 132" aria-hidden="true">
              <circle cx="66" cy="66" r="56" fill="none" stroke="#ECEAE3" stroke-width="12" />
              <circle v-if="doneCount" cx="66" cy="66" r="56" fill="none" stroke="#3F7455" stroke-width="12" stroke-linecap="round"
                      :stroke-dasharray="dash" transform="rotate(-90 66 66)" />
            </svg>
            <span class="num ring__num">{{ doneCount }}<span class="ring__total">/{{ steps.length }}</span></span>
          </div>
          <span class="ring__label">补完进度</span>
        </div>
        <ul class="steps">
          <li v-for="s in steps" :key="s.id" class="steps__item" :class="'steps__item--' + stepState(s)">
            <span class="steps__mark" :class="'steps__mark--' + stepState(s)">{{ s.done ? '✓' : '' }}</span>
            <span class="sr-only">{{ s.done ? '已完成：' : '' }}</span>{{ s.title }}
          </li>
        </ul>
      </div>

      <div v-else class="docs">
        <div v-for="g in groups" :key="g.name" class="docs__group">
          <div class="docs__head">
            <span class="docs__name">{{ g.name }}</span>
            <span class="docs__count">{{ g.items.length }} 份</span>
          </div>
          <a v-for="d in g.items" :key="d.id" class="docs__item" :href="docHref(d)">
            <span v-if="!d.has_content" class="docs__empty" title="还没有内容"></span>
            <span v-if="!d.has_content" class="sr-only">（还没有内容）</span>
            {{ d.name }}
          </a>
        </div>
      </div>

      <div class="world__foot">
        <span v-if="!finished" class="world__stat">设定已有内容 {{ filled }} / {{ world.docs.length }}</span>
        <template v-else-if="recent.length">
          <span class="world__changes-label">最近改动</span>
          <span v-for="c in recent" :key="c.key" class="chip" :class="c.who === 'ai' ? 'chip--ai' : 'chip--mine'">{{ c.text }}</span>
        </template>
      </div>
    </section>`,
};
