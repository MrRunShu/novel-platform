import { onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ErrorNotice from "../components/ErrorNotice.js";
import { api, errorText } from "../api.js";
import { ENTER_VOLUME as L } from "../labels.js";
import { overviewRoute, volumePath } from "../nodes.js";

// 确认卡、总览建议位的"进入正文创作"落在这一页：让后端建好第一卷（若还没有）并算出该进哪一卷，然后用 replace 跳过去，
// 这样浏览器的后退不会回到这个过渡页再建一次。建卷是在到这一页时做的，不是渲染按钮时做的。
export default {
  components: { ErrorNotice },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const error = ref("");
    let alive = true; // 请求期间作者已经点去别处，就不再把他拉回来

    async function enter() {
      error.value = "";
      const novelId = route.params.id;
      try {
        const { volume } = await api("POST", `/novels/${encodeURIComponent(novelId)}/enter-volume`);
        if (alive) router.replace(volumePath(novelId, volume));
      } catch (e) {
        if (alive) error.value = L.failed(errorText(e));
      }
    }
    watch(() => route.params.id, enter, { immediate: true }); // 侧栏换书时本页不会重建
    onBeforeUnmount(() => (alive = false));

    return { error, enter, L, back: () => overviewRoute(route.params.id) };
  },
  template: `
    <div class="page page--tight">
      <ErrorNotice v-if="error" :text="error" @retry="enter" />
      <p v-else class="page__hint" role="status">{{ L.working }}</p>
      <router-link v-if="error" class="btn" :to="back()">{{ L.back }}</router-link>
    </div>`,
};
