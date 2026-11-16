import { computed, ref, watch } from "vue";
import Icon from "./Icon.js";
import { formatNumber, volumeLabel, volumeTitle } from "../format.js";

const MAX_DOTS = 12; // 故事卡再多，圆点排不下，只画到这个数
const spineHeight = (v) => 64 + v.chapters * 2; // 画布：64 + 章数 × 2，章越多书脊越高

// 书脊书架：每卷一根书脊，点一下抽出来，下面显示这一卷的概况
export default {
  components: { Icon },
  props: {
    novelId: { type: String, required: true },
    volumes: { type: Array, required: true },
    adding: Boolean,
  },
  emits: ["add"],
  setup(props) {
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
        style: { height: spineHeight(v) + "px" },
      })),
    );
    const current = computed(() => items.value[sel.value]);
    const totalChapters = computed(() => props.volumes.reduce((n, v) => n + v.chapters, 0));
    const caption = computed(() => (current.value.name ? `${current.value.no} · ${current.value.name}` : current.value.no));
    const dots = computed(() => Math.min(current.value.cards, MAX_DOTS));
    const href = computed(() => `#/n/${encodeURIComponent(props.novelId)}/volume/${encodeURIComponent(current.value.id)}`);
    const step = (d) => (sel.value = Math.max(0, Math.min(last.value, sel.value + d)));

    return { items, sel, last, current, totalChapters, caption, dots, href, step, formatNumber };
  },
  template: `
    <section class="writing" aria-label="写作">
      <div class="writing__head">
        <div class="panel-head__text">
          <span class="panel-head__sub">写作</span>
          <span class="writing__caption">{{ caption }}</span>
        </div>
        <div class="writing__tools">
          <button type="button" class="pill-btn" :disabled="adding" @click="$emit('add')">＋ 新增一卷</button>
          <button type="button" class="round-btn" aria-label="上一卷" :disabled="sel === 0" @click="step(-1)"><Icon name="prev" :size="20" /></button>
          <button type="button" class="round-btn" aria-label="下一卷" :disabled="sel === last" @click="step(1)"><Icon name="next" :size="20" /></button>
        </div>
      </div>

      <div class="niche">
        <div class="spines" role="group" aria-label="全部卷">
          <button v-for="v in items" :key="v.id" type="button" class="spine" :class="{ 'spine--current': v.i === last }"
                  :style="v.style" :aria-label="v.label" :title="v.label" :aria-pressed="v.i === sel" @click="sel = v.i">
            <span class="spine__name" :class="{ 'spine__name--no': !v.name }">{{ v.shown }}</span>
          </button>
        </div>
        <div class="niche__board" aria-hidden="true"></div>
      </div>

      <div class="pulled">
        <div class="pulled__top">
          <div class="pulled__main">
            <div class="pulled__title">
              <span class="pulled__swatch" :class="{ 'pulled__swatch--current': sel === last }" aria-hidden="true"></span>
              <span class="pulled__name">{{ current.shown }}</span>
              <span v-if="current.name" class="pulled__no">{{ current.no }}</span>
            </div>
            <div class="pulled__tags">
              <span class="tag">卷纲 {{ current.has_outline ? '已立' : '未立' }}</span>
              <span class="tag tag--plain">共 {{ items.length }} 卷 · 已写 {{ formatNumber(totalChapters) }} 章</span>
            </div>
          </div>
          <a class="go-btn" :href="href" aria-label="进入这一卷"><Icon name="arrow" /></a>
        </div>
        <div class="pulled__bottom">
          <div class="pulled__cards">
            <div class="dots" aria-hidden="true"><span v-for="n in dots" :key="n" class="dots__dot"></span></div>
            <span class="pulled__hint">{{ current.cards ? '故事卡 ' + current.cards : '还没有故事卡' }}</span>
          </div>
          <div class="pulled__chapters">
            <span class="num pulled__chapters-num">{{ formatNumber(current.chapters) }}</span>
            <span class="pulled__chapters-unit">章</span>
          </div>
        </div>
      </div>
    </section>`,
};
