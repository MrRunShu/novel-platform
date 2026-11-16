import { ref, watch } from "vue";
import { useRoute } from "vue-router";
import ErrorNotice from "../components/ErrorNotice.js";
import NextStepBanner from "../components/NextStepBanner.js";
import WorldCard from "../components/WorldCard.js";
import VolumeShelf from "../components/VolumeShelf.js";
import UsageCard from "../components/UsageCard.js";
import SoonCard from "../components/SoonCard.js";
import { api, errorText } from "../api.js";
import { latestOnly } from "../latest.js";

export default {
  components: { ErrorNotice, NextStepBanner, WorldCard, VolumeShelf, UsageCard, SoonCard },
  setup() {
    const route = useRoute();
    const data = ref(null);
    const error = ref("");
    const adding = ref(false);
    const path = () => `/novels/${encodeURIComponent(route.params.id)}`;

    const beginLoad = latestOnly(); // 换书时慢的旧请求不能盖掉新的
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const overview = await api("GET", path() + "/overview");
        if (isLatest()) data.value = overview;
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }

    // 新卷的名字到整卷页再起，这里只建
    async function addVolume() {
      adding.value = true;
      try {
        await api("POST", path() + "/volumes");
        await load();
      } catch (e) {
        error.value = errorText(e);
      } finally {
        adding.value = false;
      }
    }

    // 侧栏换书时本页不会重建，得自己重新拉
    watch(() => route.params.id, () => { data.value = null; load(); }, { immediate: true });

    return { data, error, adding, load, addVolume };
  },
  template: `
    <div class="page page--tight">
      <div class="page__head">
        <span class="page__crumb">总览</span>
        <h1 v-if="data" class="page__title">{{ data.title }}</h1>
      </div>

      <ErrorNotice v-if="error" :text="error" @retry="load" />
      <p v-else-if="!data" class="page__hint">加载中…</p>

      <template v-if="data">
        <NextStepBanner :next="data.next" :novel-id="$route.params.id" />
        <div class="ov-row">
          <WorldCard :novel-id="$route.params.id" :world="data.world" :changes="data.changes" />
          <VolumeShelf :novel-id="$route.params.id" :volumes="data.volumes" :adding="adding" @add="addVolume" />
        </div>
        <div class="aux">
          <UsageCard :usage="data.usage" />
          <SoonCard icon="image" title="设定图" sub="给角色、魔物画设定图" />
          <SoonCard icon="search" title="调研" sub="为设定查资料" />
        </div>
      </template>
    </div>`,
};
