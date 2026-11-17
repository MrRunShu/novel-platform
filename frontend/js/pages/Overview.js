import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import InlineName from "../components/InlineName.js";
import ErrorNotice from "../components/ErrorNotice.js";
import NextStepBanner from "../components/NextStepBanner.js";
import WorldCard from "../components/WorldCard.js";
import VolumeShelf from "../components/VolumeShelf.js";
import UsageCard from "../components/UsageCard.js";
import SoonCard from "../components/SoonCard.js";
import { api, errorText } from "../api.js";
import { latestOnly } from "../latest.js";
import { relativeTime } from "../format.js";
import { renameNovel, bookTitle, isUntitled } from "../stores/novel.js";

export default {
  components: { InlineName, ErrorNotice, NextStepBanner, WorldCard, VolumeShelf, UsageCard, SoonCard },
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

    // 右上"昨天 21:40 停在 …"；没记过位置就不显示
    const lastAt = computed(() => {
      const p = data.value?.last_position;
      return p ? [relativeTime(p.time), p.label && "停在 " + p.label].filter(Boolean).join(" ") : "";
    });

    const shownTitle = computed(() => (data.value ? bookTitle(data.value) : ""));

    // 空串是合法的书名（回到未命名）；保存后侧栏和路径栏随书列表刷新
    async function rename(title) {
      await renameNovel(route.params.id, title);
      data.value.title = title;
    }

    return { data, error, adding, load, addVolume, lastAt, shownTitle, isUntitled, rename };
  },
  template: `
    <div class="page page--tight">
      <div class="ov-head">
        <div class="page__head">
          <span class="page__crumb">总览</span>
          <h1 v-if="data" class="page__title" :class="{ untitled: isUntitled(data) }" :title="shownTitle">
            <InlineName dbl :value="data.title" label="书名" placeholder="给这本书起个名" :save="rename">{{ shownTitle }}</InlineName>
          </h1>
        </div>
        <span v-if="lastAt" class="ov-head__last" :title="lastAt">{{ lastAt }}</span>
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
