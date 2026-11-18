import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { latestOnly } from "../latest.js";
import { actionRoute } from "../nodes.js";

// 总览的"建议位"：一条细条，里面是排好优先级的建议；没有建议时整个不显示。
// items 的每一条是 {tag, title, note, primary: {label, action, target?}, priority}，priority 数字小的在前。
// 默认只显示第一条，两条以上时由用户点"下一条"切换，不自动轮换。
export default {
  props: { items: { type: Array, required: true }, novelId: { type: String, required: true } },
  setup(props) {
    const router = useRouter();
    const sorted = computed(() => [...props.items].sort((a, b) => a.priority - b.priority));
    const index = ref(0);
    const current = computed(() => sorted.value[index.value % sorted.value.length] ?? null);
    watch(sorted, () => (index.value = 0)); // 建议换了（换书、刷新）就回到第一条
    const next = () => (index.value = (index.value + 1) % sorted.value.length);

    const route = ref(null); // 写章动作要先查卡在哪一卷，所以是异步算出来的
    const beginResolve = latestOnly();
    watch(
      () => [current.value?.primary, props.novelId],
      async ([primary, novelId]) => {
        const isLatest = beginResolve();
        const to = primary ? await actionRoute(primary, novelId).catch(() => null) : null;
        if (isLatest()) route.value = to;
      },
      { immediate: true },
    );
    const go = () => router.push(route.value);
    return { sorted, index, current, next, route, go };
  },
  template: `
    <section v-if="current" class="suggest" aria-label="建议">
      <div class="suggest__text">
        <span class="suggest__tag">● {{ current.tag }}</span>
        <span class="suggest__title" :title="current.title">{{ current.title }}</span>
        <span class="suggest__note" :title="current.note">{{ current.note }}</span>
      </div>
      <div v-if="sorted.length > 1" class="suggest__more">
        <span v-for="(_, i) in sorted" :key="i" class="suggest__dot" :class="{ 'suggest__dot--on': i === index }" aria-hidden="true"></span>
        <button type="button" class="suggest__next" aria-label="下一条建议" @click="next">下一条 ›</button>
      </div>
      <button v-if="route" type="button" class="suggest__go" @click="go">{{ current.primary.label }}</button>
    </section>`,
};
