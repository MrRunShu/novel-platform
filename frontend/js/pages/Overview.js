import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import InlineName from "../components/InlineName.js";
import ErrorNotice from "../components/ErrorNotice.js";
import NextStepBanner from "../components/NextStepBanner.js";
import VolumeShelf from "../components/VolumeShelf.js";
import LinesCard from "../components/lines/LinesCard.js";
import UsageCard from "../components/UsageCard.js";
import SoonCard from "../components/SoonCard.js";
import { api, errorText } from "../api.js";
import { BOOK, LOOSE_CARDS, WORLD } from "../labels.js";
import { latestOnly } from "../latest.js";
import { cardRoute, newCardRoute, worldRoute } from "../nodes.js";
import { renameNovel, bookTitle, isUntitled } from "../stores/novel.js";

export default {
  components: { InlineName, ErrorNotice, NextStepBanner, VolumeShelf, LinesCard, UsageCard, SoonCard },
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

    // 建议位的来源。这轮只有系统算出的"下一步"：阶段交接时给一条，进入写作循环后不给（由写作卡上的按钮承接）
    const suggestions = computed(() => {
      const next = data.value?.next;
      if (!next || next.stage !== "handoff") return [];
      return [{ tag: "下一步", title: next.text, note: next.note, primary: next.primary, priority: 1 }];
    });

    const shownTitle = computed(() => (data.value ? bookTitle(data.value) : ""));

    // 空串是合法的书名（回到未命名）；保存后侧栏和路径栏随书列表刷新
    async function rename(title) {
      await renameNovel(route.params.id, title);
      data.value.title = title;
    }

    // 不属于任何卷的故事卡：新书没有卷，从这里建第一张卡
    const newCardTo = computed(() => newCardRoute(route.params.id));
    const cardTo = (cardId) => cardRoute(route.params.id, cardId);

    return { data, error, adding, load, addVolume, suggestions, shownTitle, isUntitled, rename, newCardTo, cardTo, worldTo: computed(() => worldRoute(route.params.id)), W: WORLD, B: BOOK, LC: LOOSE_CARDS };
  },
  template: `
    <div class="page page--tight page--fit">
      <div class="page__head">
        <span class="page__crumb">总览</span>
        <h1 v-if="data" class="page__title page__title--editable">
          <InlineName :value="data.title" label="书名" placeholder="给这本书起个名" :save="rename">
            <span class="inline-name__text" :class="{ untitled: isUntitled(data) }">{{ shownTitle }}</span>
          </InlineName>
        </h1>
      </div>

      <ErrorNotice v-if="error" :text="error" @retry="load" />
      <p v-else-if="!data" class="page__hint">加载中…</p>

      <template v-if="data">
        <NextStepBanner :items="suggestions" :novel-id="$route.params.id" />
        <div class="ov-row">
          <VolumeShelf :novel-id="$route.params.id" :volumes="data.volumes" :adding="adding" @add="addVolume" />
        </div>
        <div class="aux">
          <router-link class="aux__card reader-entry lit" :to="worldTo">
            <div class="usage__head"><span class="usage__title">{{ W.title }}</span><span class="usage__when">›</span></div>
            <span class="usage__total">{{ W.count(data.world) }}</span>
          </router-link>
          <section class="aux__card loose-cards" :aria-label="LC.title">
            <div class="usage__head">
              <span class="usage__title">{{ LC.title }}</span>
              <router-link class="soft-btn soft-btn--bold" :to="newCardTo">{{ LC.add }}</router-link>
            </div>
            <span v-if="!data.loose_cards.length" class="loose-cards__empty">{{ LC.empty }}</span>
            <router-link v-for="c in data.loose_cards" :key="c.id" class="loose-cards__row lit" :to="cardTo(c.id)">
              <span class="loose-cards__name" :title="c.title">{{ c.title || LC.untitled }}</span>
              <span class="loose-cards__meta num">{{ LC.chapters(c.chapters) }}</span>
            </router-link>
          </section>
          <LinesCard v-if="data.lines" :novel-id="$route.params.id" :lines="data.lines" />
          <router-link class="aux__card reader-entry lit" :to="'/n/' + encodeURIComponent($route.params.id) + '/book'">
            <div class="usage__head"><span class="usage__title">{{ B.title }}</span><span class="usage__when">›</span></div>
            <span class="usage__total">{{ B.entry }}</span>
          </router-link>
          <UsageCard :usage="data.usage" />
          <SoonCard icon="image" title="设定图" sub="给角色、魔物画设定图" />
          <SoonCard icon="search" title="调研" sub="为设定查资料" />
        </div>
      </template>
    </div>`,
};
