import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import CardBoard from "../components/CardBoard.js";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import InlineName from "../components/InlineName.js";
import InPlaceText from "../components/InPlaceText.js";
import PageFrame from "../components/PageFrame.js";
import VolumeToc from "../components/VolumeToc.js";
import { api, errorText } from "../api.js";
import { volumeTitle } from "../format.js";
import { VOLUME_PAGE } from "../labels.js";
import { latestOnly } from "../latest.js";
import { nodePath, overviewRoute, volumePath } from "../nodes.js";
import { refreshSuggestions } from "../stores/chat.js";
import { novels, UNTITLED } from "../stores/novel.js";

// 整卷页：本卷梗概、完结条件两格，正问着的那件事，和这一卷的故事卡。
export default {
  components: { CardBoard, ChatPanel, CrumbBar, ErrorNotice, InlineName, InPlaceText, PageFrame, VolumeToc },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const volumes = ref(null);
    const volume = ref(null);
    const cards = ref(null);
    const error = ref("");
    const own = ref("");
    const id = computed(() => route.params.id);
    const vol = computed(() => route.params.volume);
    const novelPath = () => `/novels/${encodeURIComponent(id.value)}`;
    const volPath = () => `${novelPath()}/volumes/${encodeURIComponent(vol.value)}`;

    const beginLoad = latestOnly(); // 换书、换卷后，慢的旧请求不能盖掉新的
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const list = await api("GET", novelPath() + "/volumes");
        if (!isLatest()) return;
        // 地址里的卷不存在（旧链接）：回总览，不显示错误
        if (!list.some((x) => x.id === vol.value)) return void router.replace(overviewRoute(id.value));
        const [v, c] = await Promise.all([api("GET", volPath()), api("GET", volPath() + "/cards")]);
        if (isLatest()) [volumes.value, volume.value, cards.value] = [list, v, c];
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch([id, vol], () => {
      volumes.value = volume.value = cards.value = null;
      load();
    }, { immediate: true });

    const crumbs = computed(() => {
      if (!volume.value) return null;
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      return [book, { text: volumeTitle(volume.value) }];
    });
    async function save(cells) {
      await api("PUT", volPath(), cells);
      await load();
    }
    async function answer(given) {
      try {
        await api("POST", volPath() + "/plan/answer", { ask_id: volume.value.plan.question.ask_id, ...given });
        own.value = "";
        await load();
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const cardPath = (card) => `${novelPath()}/cards/${encodeURIComponent(card.id)}`;
    async function removeCard(card) {
      await api("DELETE", cardPath(card));
      await load();
    }
    async function acceptCard(card) {
      await api("POST", cardPath(card) + "/accept");
      refreshSuggestions(); // 聊天里这张卡的建议卡也该收起
      await load();
    }
    async function addVolume(premise, name) {
      const made = await api("POST", novelPath() + "/volumes", { premise, name: name.trim() });
      router.push(volumePath(id.value, made.id));
    }
    return {
      id, vol, volumes, volume, cards, error, own, crumbs, back: computed(() => nodePath(id.value, "world")),
      load, save, answer, removeCard, acceptCard, addVolume, UNTITLED, V: VOLUME_PAGE,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="volume" :loading="!volume && !error">
        <template #toc>
          <VolumeToc v-if="volumes" :novel-id="id" :volumes="volumes" :current="vol" :back="back" :add="addVolume" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="'volume:' + vol" suggest :suggest-volume="vol" @changed="load" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!volume" class="page__hint">加载中…</p>

        <template v-else>
          <div class="doc-head"><div class="doc-head__text">
            <h1 class="doc-head__title">
              <InlineName :value="volume.name" label="卷名" placeholder="给这一卷起个名字" :save="(name) => save({ name })">
                <span class="inline-name__text" :class="{ untitled: !volume.name }">{{ volume.name || UNTITLED }}</span>
              </InlineName>
            </h1>
            <span class="doc-head__kicker">{{ V.premise }}</span>
            <InPlaceText :value="volume.premise.text" :label="V.premise" :max="2000" :save="(premise) => save({ premise })" />
            <span class="doc-head__kicker">{{ V.ending }}</span>
            <InPlaceText :value="volume.ending.text" :label="V.ending" :placeholder="V.endingHolder" :save="(ending) => save({ ending })" />
          </div></div>

          <form v-if="volume.plan.question" class="name-form" @submit.prevent="answer({ text: own })">
            <p>{{ volume.plan.question.title }}</p>
            <button v-for="o in volume.plan.question.options" :key="o.id" type="button" class="soft-btn" @click="answer({ option: o.id })">{{ o.text }}</button>
            <input v-model="own" class="input" :placeholder="V.own" :aria-label="V.own" />
            <button type="submit" class="soft-btn soft-btn--deep" :disabled="!own.trim()">{{ V.answer }}</button>
            <button type="button" class="soft-btn" @click="answer({ leave: 'this' })">{{ V.leave }}</button>
          </form>

          <CardBoard :novel-id="id" :volume="vol" :cards="cards" :remove="removeCard" :accept="acceptCard" />
        </template>
      </PageFrame>
    </div>`,
};
