import { computed } from "vue";
import { useRouter } from "vue-router";
import { actionRoute } from "../nodes.js";

export default {
  props: { next: { type: Object, required: true }, novelId: { type: String, required: true } },
  setup(props) {
    const router = useRouter();
    const route = computed(() => actionRoute(props.next.primary, props.novelId));
    const go = () => router.push(route.value);
    return { route, go };
  },
  template: `
    <section class="next" aria-label="下一步">
      <div class="next__text">
        <span class="next__tag">● 下一步</span>
        <span class="next__title">{{ next.text }}</span>
      </div>
      <button v-if="route" type="button" class="btn btn--lg" @click="go">{{ next.primary.label }}</button>
    </section>`,
};
