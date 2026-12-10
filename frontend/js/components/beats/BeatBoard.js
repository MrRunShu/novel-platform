import { computed, ref, watch } from "vue";
import { api, errorText } from "../../api.js";
import { composedCardRow } from "../../chatSession.js";
import { BEATS } from "../../labels.js";
import { latestOnly } from "../../latest.js";
import { cardRoute } from "../../nodes.js";
import { askChat, postToChat, refreshSuggestions } from "../../stores/chat.js";
import ConfirmDialog from "../ConfirmDialog.js";
import ErrorNotice from "../ErrorNotice.js";
import BeatCard from "./BeatCard.js";
import BeatForm from "./BeatForm.js";

// 整卷页的节拍表（画布 Volume 第 4 页）：一卷一张，一个节拍一张小卡，按故事卡分组，还没合成卡的节拍在后面。
// 接口调用和"检验"的状态都在这里：
// - 检验开关默认关，关着不调接口；打开才让 AI 检验一次，结果（相邻节拍的"所以／但是"、每个节拍三项检查）只放在内存里，
//   节拍一有改动就清空，不会拿旧结果对着新节拍；清空后点"重新检验"再来一次（每次检验都是一次模型调用，所以不自动重跑）。
// - 勾一个或几个相邻、还没合成卡的节拍，"合成一张建议卡"：卡发到聊天里等作者采纳，聊天里放一行"已改：…"，撤销就是拒绝这张建议卡。
// - 节拍卡上的"挂到故事卡…"：挂到这一卷已有的卡上，或不挂卡（PUT /beats/{id}/card），后端要求同一张卡的节拍挨在一起。
// tick 加一就重取（聊天里 AI 提了节拍、撤销了某一行之后，页面通知这里）。
const enc = encodeURIComponent;

const linkWord = (word) => (word === "断了" ? BEATS.linkBroken : word);

export default {
  components: { BeatCard, BeatForm, ConfirmDialog, ErrorNotice },
  props: {
    novelId: { type: String, required: true },
    volume: { type: String, required: true },
    tick: { type: Number, default: 0 },
  },
  emits: ["cards-changed"],
  setup(props, { emit }) {
    const base = () => `/novels/${enc(props.novelId)}`;
    const volPath = () => `${base()}/volumes/${enc(props.volume)}`;
    const beats = ref(null);
    const cards = ref([]); // 这一卷能挂的卡 [{id, title}]：给节拍卡的"挂到故事卡…"菜单
    const error = ref("");
    const actionError = ref("");
    const selected = ref([]);
    const forming = ref(false);
    const lineOptions = ref([]);
    const seedOptions = ref([]);
    const removing = ref(null);
    const busy = ref(false);
    const checkOn = ref(false);
    const checkBusy = ref(false);
    const checkError = ref("");
    const check = ref(null); // {links: Map("从>到" → 所以/但是/断了), items: Map(节拍 id → 检验项)}
    let signature = "";
    const begin = latestOnly();

    const selectable = (b) => b.state === "" && !b.card;

    async function load() {
      const isLatest = begin();
      try {
        const [rows, allCards] = await Promise.all([api("GET", volPath() + "/beats"), api("GET", volPath() + "/cards")]);
        if (!isLatest()) return;
        cards.value = allCards.filter((c) => c.pending !== "rejected").map((c) => ({ id: c.id, title: c.title }));
        const now = JSON.stringify(rows);
        if (now !== signature) {
          signature = now;
          check.value = null;
        }
        beats.value = rows;
        error.value = "";
        selected.value = selected.value.filter((id) => rows.some((b) => b.id === id && selectable(b)));
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(() => [props.novelId, props.volume, props.tick], load, { immediate: true });

    async function runCheck() {
      checkBusy.value = true;
      checkError.value = "";
      const asked = signature;
      try {
        const r = await api("POST", volPath() + "/beats/check");
        if (asked !== signature) return; // 检验期间节拍改了：结果作废
        check.value = { links: new Map(r.links.map((l) => [`${l.from_id}>${l.to_id}`, l.link])), items: new Map(r.items.map((i) => [i.id, i])) };
      } catch (e) {
        checkError.value = errorText(e);
      } finally {
        checkBusy.value = false;
      }
    }
    watch(checkOn, (on) => {
      if (on && !check.value && !checkBusy.value && beats.value?.length) runCheck();
    });

    // 一件事做完就重取；失败把后端的话放在页面上
    async function act(call) {
      actionError.value = "";
      try {
        await call();
        await load();
      } catch (e) {
        actionError.value = errorText(e);
      }
    }
    const decide = (b, what) => act(() => api("POST", `${base()}/pending/${enc(b.id)}/${what}`));
    const move = (b, delta) => act(() => api("POST", `${base()}/beats/${enc(b.id)}/move`, { delta }));
    const claim = (b, cardId) => act(() => api("PUT", `${base()}/beats/${enc(b.id)}/card`, { card_id: cardId }));
    const saveBeat = (b, fields) => api("PUT", `${base()}/beats/${enc(b.id)}`, fields).then(load);
    const confirmRemove = () => {
      const b = removing.value;
      removing.value = null;
      return act(() => api("DELETE", `${base()}/beats/${enc(b.id)}`));
    };
    const askAi = () => askChat(props.novelId, `volume:${props.volume}`, BEATS.askText);

    async function openForm() {
      forming.value = true;
      try {
        const [allLines, allSeeds] = await Promise.all([api("GET", base() + "/lines"), api("GET", base() + "/seeds")]);
        lineOptions.value = allLines.filter((l) => !l.state);
        seedOptions.value = allSeeds.filter((s) => s.id && s.status === "planted");
      } catch (e) {
        actionError.value = errorText(e);
      }
    }
    const addBeat = (fields) => api("POST", volPath() + "/beats", fields).then(load);

    // 合成：选中的必须在这一卷的节拍序列里连续
    const picked = computed(() => (beats.value ?? []).map((b, i) => ({ b, i })).filter((x) => selected.value.includes(x.b.id)));
    const adjacent = computed(() => picked.value.every((x, k) => k === 0 || x.i === picked.value[k - 1].i + 1));
    const toggle = (b) => (selected.value = selected.value.includes(b.id) ? selected.value.filter((id) => id !== b.id) : [...selected.value, b.id]);
    async function compose() {
      const chosen = picked.value;
      busy.value = true;
      actionError.value = "";
      try {
        const { card_id } = await api("POST", volPath() + "/beats/compose", { beat_ids: chosen.map((x) => x.b.id) });
        selected.value = [];
        await load();
        const title = beats.value.find((b) => b.card?.id === card_id)?.card.title ?? "";
        const text = BEATS.composed(chosen[0].i + 1, chosen[chosen.length - 1].i + 1, title);
        postToChat(props.novelId, `volume:${props.volume}`, composedCardRow(props.novelId, props.volume, card_id, text));
        refreshSuggestions();
        emit("cards-changed");
      } catch (e) {
        actionError.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }

    // 按卡分组：相邻的节拍卡一样就同一组；检验打开且有结果时，节拍之间插连接词，跨卡的那一行写"↑ 和上一张卡的最后一个节拍：…"
    const cardOf = (b) => b.card?.id ?? "";
    const groupHead = (b) => {
      const G = BEATS.group;
      if (!b.card) return { tag: G.none, tone: "none", title: "", note: G.noneNote };
      if (b.card.pending === "new") return { tag: G.suggested, tone: "ai", title: b.card.title, note: G.suggestedNote };
      return { tag: G.card(b.card.status), tone: "card", title: b.card.title, note: "", cardId: b.card.id };
    };
    const items = computed(() => {
      const list = beats.value ?? [];
      const out = [];
      list.forEach((b, i) => {
        const first = i === 0 || cardOf(b) !== cardOf(list[i - 1]);
        if (first) out.push({ type: "group", key: "g" + i, ...groupHead(b) });
        const word = checkOn.value && check.value && i > 0 ? check.value.links.get(`${list[i - 1].id}>${b.id}`) : null;
        if (word) out.push({ type: "link", key: "l" + i, text: first ? BEATS.linkAcross(linkWord(word)) : linkWord(word), broken: word === "断了" });
        out.push({
          type: "beat", key: b.id, beat: b, no: i + 1,
          canUp: list.some((o, j) => j < i && cardOf(o) === cardOf(b)),
          canDown: list.some((o, j) => j > i && cardOf(o) === cardOf(b)),
        });
      });
      return out;
    });

    const summary = computed(() => {
      const list = beats.value ?? [];
      const count = (node) => list.filter((b) => b.node === node).length;
      return BEATS.summary(list.length, count("written"), count("merged"), new Set(list.filter((b) => b.card).map((b) => b.card.id)).size);
    });

    return {
      L: BEATS, beats, cards, claim, error, actionError, selected, forming, lineOptions, seedOptions, removing, busy, checkOn, checkBusy, checkError, check,
      items, summary, picked, adjacent, selectable, load, runCheck, decide, move, saveBeat, confirmRemove, askAi, openForm, addBeat, toggle, compose,
      cardTo: (id) => cardRoute(props.novelId, props.volume, id),
      verdict: (b) => (checkOn.value && check.value ? check.value.items.get(b.id) ?? null : null),
    };
  },
  template: `
    <section class="beats" aria-label="节拍表">
      <div class="beats__head">
        <div class="beats__title">
          <h1 class="doc-head__title">{{ L.name }}</h1>
          <span class="beats__sum">{{ summary }}</span>
        </div>
        <div class="beats__tools">
          <button type="button" class="beats__switch" :class="{ 'beats__switch--on': checkOn }" :aria-pressed="checkOn" @click="checkOn = !checkOn"><span class="beats__knob" aria-hidden="true"></span>{{ L.check }}</button>
          <button v-if="beats?.length" type="button" class="beats__ask" @click="askAi">{{ L.askMore }}</button>
        </div>
      </div>

      <ErrorNotice v-if="error" :text="error" :on-retry="load" />
      <p v-else-if="!beats" class="page__hint">{{ L.loading }}</p>
      <template v-else>
        <ErrorNotice v-if="actionError" :text="actionError" :on-discard="() => (actionError = '')" />
        <p v-if="checkOn && checkBusy" class="beats__status" role="status">{{ L.checking }}</p>
        <ErrorNotice v-else-if="checkOn && checkError" :text="checkError" :on-retry="runCheck" />
        <p v-else-if="checkOn && beats.length && !check" class="beats__status">{{ L.staleCheck }}<button type="button" class="soft-btn soft-btn--bold" @click="runCheck">{{ L.recheck }}</button></p>

        <div v-if="!beats.length" class="beats__empty">
          <p class="serif beats__empty-text">{{ L.emptyLines[0] }}<br>{{ L.emptyLines[1] }}</p>
          <button type="button" class="honey" @click="askAi">{{ L.askFirst }}</button>
          <span class="beats__note">{{ L.emptyNote }}</span>
        </div>

        <div v-if="beats.length" class="beats__list">
          <template v-for="it in items" :key="it.key">
            <div v-if="it.type === 'group'" class="beats__group">
              <span class="beats__tag" :class="'beats__tag--' + it.tone">{{ it.tag }}</span>
              <span v-if="it.title" class="serif beats__gtitle" :title="it.title">{{ it.title }}</span>
              <router-link v-if="it.cardId" class="beats__go lit" :to="cardTo(it.cardId)">{{ L.group.enter }}</router-link>
              <span v-if="it.note" class="beats__gnote">{{ it.note }}</span>
            </div>
            <div v-else-if="it.type === 'link'" class="beats__link" :title="it.broken ? L.linkBrokenTip : ''"><span>{{ it.text }}</span></div>
            <BeatCard v-else :beat="it.beat" :no="it.no" :selectable="selectable(it.beat)" :selected="selected.includes(it.beat.id)" :verdict="verdict(it.beat)"
                      :can-up="it.canUp" :can-down="it.canDown" :save="(f) => saveBeat(it.beat, f)" :cards="cards"
                      @claim="(id) => claim(it.beat, id)" @toggle="toggle(it.beat)" @adopt="decide(it.beat, 'accept')" @reject="decide(it.beat, 'reject')" @move="(d) => move(it.beat, d)" @remove="removing = it.beat" />
          </template>

          <div v-if="picked.length >= 1" class="beats__compose">
            <span>{{ L.selected(picked.length) }}</span>
            <button type="button" class="soft-btn soft-btn--deep" :disabled="busy || !adjacent" @click="compose">{{ busy ? L.composing : picked.length === 1 ? L.composeOne : L.compose }}</button>
            <span class="beats__note" :class="{ 'beats__note--warn': !adjacent }">{{ adjacent ? L.composeNote : L.notAdjacent }}</span>
          </div>
        </div>

        <BeatForm v-if="forming" :lines="lineOptions" :seeds="seedOptions" :submit="addBeat" @done="forming = false" @cancel="forming = false" />
        <button v-else type="button" class="beats__write lit" @click="openForm">{{ L.write }}</button>

        <div v-if="beats.length" class="beats__legend"><span v-for="t in L.legend" :key="t">{{ t }}</span></div>
      </template>

      <ConfirmDialog v-if="removing" :title="L.removeTitle" :message="L.removeMessage(removing.goal)" warm confirm-label="删除" @confirm="confirmRemove" @cancel="removing = null" />
    </section>`,
};
