import { ref, watch } from "vue";
import { useRouter } from "vue-router";
import { latestOnly } from "../latest.js";
import { actionRoute } from "../nodes.js";

export default {
  props: { next: { type: Object, required: true }, novelId: { type: String, required: true } },
  setup(props) {
    const router = useRouter();
    const route = ref(null); // 写章动作要先查卡在哪一卷，所以是异步算出来的
    const beginResolve = latestOnly();
    watch(
      () => [props.next.primary, props.novelId],
      async ([primary, novelId]) => {
        const isLatest = beginResolve();
        const to = await actionRoute(primary, novelId).catch(() => null);
        if (isLatest()) route.value = to;
      },
      { immediate: true },
    );
    const go = () => router.push(route.value);
    return { route, go };
  },
  template: `
    <section class="next" aria-label="下一步">
      <div class="next__text">
        <span class="next__tag">● 下一步</span>
        <span class="next__title" :title="next.text">{{ next.text }}</span>
      </div>
      <button v-if="route" type="button" class="btn btn--lg" @click="go">{{ next.primary.label }}</button>
    </section>`,
};
