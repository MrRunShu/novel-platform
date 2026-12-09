import { computed, ref, watch } from "vue";
import Icon from "./Icon.js";
import ConfirmDialog from "./ConfirmDialog.js";
import { UNTITLED } from "../stores/novel.js";
import { addVolumeMessage, formatNumber, volumeLabel, volumeTitle } from "../format.js";
import { VOLUME_SHELF } from "../labels.js";

const spineHeight = (v) => (v.status === "empty" ? 104 : 104 + Math.round(v.chapters * 1.1)); // 画布：104 + 章数 × 1.1，没开始的卷固定最矮
const SLOTS = 7; // 卷少时书架上凑到约这么多个槽位（卷 + 虚线空位）
const STATUS_TEXT = { done: "已写完", writing: "正在写", empty: "还没开始" };
const ghostStyle = (g) => ({ height: 92 + ((g * 23) % 40) + "px", opacity: 1 - g * 0.12 });

// 书脊书架：每卷一根书脊，点一下抽出来，下面显示这一卷的概况；最后一根"＋"虚线书脊是新增一卷
export default {
  components: { Icon, ConfirmDialog },
  props: {
    novelId: { type: String, required: true },
    volumes: { type: Array, required: true },
    adding: Boolean,
  },
  emits: ["add"],
  setup(props, { emit }) {
    const last = computed(() => props.volumes.length - 1);
    const sel = ref(last.value);
    // 新增一卷后刷新，自动抽出新卷
    watch(last, (n, old) => {
      if (n > old) sel.value = n;
      else sel.value = Math.min(sel.value, n);
    });

    const items = computed(() =>
      props.volumes.map((v, i) => ({
        ...v,
        i,
        no: volumeLabel(v.position),
        shown: volumeTitle(v),
        label: `${volumeLabel(v.position)}${v.name ? " " + v.name : ""}，${v.chapters} 章`,
        style: { height: spineHeight(v) + "px", animationDelay: i * 40 + "ms" },
      })),
    );
    const ghosts = computed(() => Array.from({ length: Math.max(0, SLOTS - props.volumes.length) }, (_, g) => ghostStyle(g)));
    const current = computed(() => items.value[sel.value]); // 零卷时是 undefined：下面读它的都先看 empty
    const empty = computed(() => props.volumes.length === 0);
    const totalChapters = computed(() => props.volumes.reduce((n, v) => n + v.chapters, 0));
    const pager = computed(() => (empty.value ? "" : `${current.value.position} / ${items.value.length}`));
    const meta = computed(() => {
      const v = current.value;
      if (!v) return "";
      const total = `共 ${items.value.length} 卷 · 已写 ${formatNumber(totalChapters.value)} 章`;
      return [`卷纲 ${v.has_outline ? "已立" : "未立"}`, STATUS_TEXT[v.status], total].join(" · ");
    });
    const cardsText = computed(() => {
      const v = current.value;
      if (!v) return "";
      if (!v.cards) return "还没有故事卡";
      return v.cards_writing ? `故事卡 ${v.cards} · ${v.cards_done} 完成 · ${v.cards_writing} 施工中` : `故事卡 ${v.cards} · 全部完成`;
    });
    // 进度条一张卡一段：先是完成的，后面是施工中的
    const segments = computed(() => (empty.value ? [] : [
      ...Array.from({ length: current.value.cards_done }, () => "done"),
      ...Array.from({ length: current.value.cards_writing }, () => "writing"),
    ]));
    const href = computed(() => (empty.value ? "" : `#/n/${encodeURIComponent(props.novelId)}/volume/${encodeURIComponent(current.value.id)}`));
    const step = (d) => (sel.value = Math.max(0, Math.min(last.value, sel.value + d)));

    // 点"＋"先确认，免得误触；确认后才通知父级新增
    const asking = ref(false);
    const addMessage = computed(() => addVolumeMessage(props.volumes));
    const confirmAdd = () => {
      if (!asking.value) return; // 对话框关闭前的重复确认不再新增
      asking.value = false;
      emit("add");
    };

    return { UNTITLED, VS: VOLUME_SHELF, empty, asking, addMessage, confirmAdd, items, ghosts, sel, last, current, pager, meta, cardsText, segments, href, step, formatNumber };
  },
  template: `
    <section class="writing" aria-label="写作">
      <div class="writing__head">
        <div class="panel-head__text">
          <span class="panel-head__sub">这本书写到哪了</span>
          <span class="writing__title">写作</span>
        </div>
        <div class="writing__tools">
          <button type="button" class="round-btn" aria-label="上一卷" :disabled="empty || sel === 0" @click="step(-1)"><Icon name="prev" :size="20" /></button>
          <span class="num writing__pager" aria-label="第几卷，共几卷">{{ pager }}</span>
          <button type="button" class="round-btn" aria-label="下一卷" :disabled="empty || sel === last" @click="step(1)"><Icon name="next" :size="20" /></button>
        </div>
      </div>

      <div class="niche">
        <div class="spines" role="group" aria-label="全部卷">
          <button v-for="v in items" :key="v.id" type="button" class="spine" :class="'spine--' + v.status"
                  :style="v.style" :aria-label="v.label" :title="v.label" :aria-pressed="v.i === sel" @click="sel = v.i">
            <span class="spine__name" :class="{ 'spine__name--no': !v.name }">{{ v.shown }}</span>
          </button>
          <button type="button" class="spine-add" aria-label="新增一卷" title="新增一卷" :disabled="adding" @click="asking = true">＋</button>
          <span v-for="(g, n) in ghosts" :key="n" class="spine-ghost" :style="g" aria-hidden="true"></span>
        </div>
        <div class="niche__board" aria-hidden="true"></div>
      </div>

      <div v-if="empty" class="pulled pulled--none">
        <span class="pulled__none">{{ VS.none }}</span>
        <button type="button" class="btn" :disabled="adding" @click="asking = true">{{ VS.addFirst }}</button>
      </div>
      <div v-else class="pulled" :class="'pulled--in' + (sel % 2)">
        <div class="pulled__top">
          <div class="pulled__main">
            <span class="pulled__bar" :class="'pulled__bar--' + current.status" aria-hidden="true"></span>
            <div class="pulled__text">
              <div class="pulled__title">
                <span class="pulled__name" :class="{ 'pulled__name--empty': !current.name }" :title="current.shown">{{ current.name || UNTITLED }}</span>
                <span class="pulled__no">{{ current.no }}</span>
              </div>
              <span class="pulled__meta">{{ meta }}</span>
            </div>
          </div>
          <div class="pulled__side">
            <div class="pulled__chapters">
              <span class="num pulled__chapters-num">{{ formatNumber(current.chapters) }}</span>
              <span class="pulled__chapters-unit">章</span>
            </div>
            <a class="go-btn" :href="href" aria-label="进入这一卷"><Icon name="arrow" /></a>
          </div>
        </div>
        <div class="pulled__bottom">
          <div class="progress" aria-hidden="true"><span v-for="(s, n) in segments" :key="n" class="progress__seg" :class="'progress__seg--' + s"></span></div>
          <span class="pulled__hint">{{ cardsText }}</span>
        </div>
      </div>

      <ConfirmDialog v-if="asking" title="新增一卷？" :message="addMessage" confirm-label="新增" @confirm="confirmAdd" @cancel="asking = false" />
    </section>`,
};
