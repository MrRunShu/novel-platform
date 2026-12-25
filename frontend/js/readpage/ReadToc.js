import { nextTick, onMounted, reactive, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph } from "../ui/index.js";
import { READ, cardName, chapterNo, pageTitle, progressText } from "./labels.js";
import { cardProgress, flattenToc } from "./pages.js";

// 目录：卷、卡、章三层，盖在正文左边的空白上。现在这一章所在的卡自动展开；选了章不自动关。
export default {
  components: { Glyph },
  props: { toc: { type: Array, required: true }, page: { type: Object, required: true } },
  emits: ["go", "close"],
  setup(props) {
    const list = ref(null);
    const opened = reactive(new Set());
    const cards = () => props.toc.flatMap((n) => (n.type === "volume" ? [{ volume: n }, ...n.cards.map((card) => ({ card, inside: true }))] : [{ card: n }]));
    const toggle = (id) => (opened.has(id) ? opened.delete(id) : opened.add(id));
    const reveal = () => nextTick(() => list.value?.querySelector(".rp-toc__row--on")?.scrollIntoView({ block: "nearest" }));
    watch(() => props.page.key, () => (opened.add(props.page.card.id), reveal()), { immediate: true });
    onMounted(reveal);
    return { list, opened, cards, toggle, cardName, cardProgress, chapterNo, flattenToc, pageTitle, progressText, READ, COMMON };
  },
  template: `
    <aside class="rp-toc" :aria-label="READ.toc">
      <div class="rp-toc__head"><span class="ui-kick">{{ READ.toc }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s" :aria-label="READ.closeToc" :title="READ.closeToc" @click="$emit('close')"><Glyph name="close" /></button></div>
      <div ref="list" class="rp-toc__list" data-scroll="list">
        <template v-for="row in cards()" :key="(row.volume || row.card).id">
          <div v-if="row.volume" class="rp-toc__row rp-toc__row--volume"><span class="rp-toc__name ui-one" :title="row.volume.name">{{ row.volume.name }}</span>
            <span class="side-tag">{{ READ.volume }}</span></div>
          <template v-else>
            <button type="button" class="rp-toc__row rp-toc__row--card" :class="{ 'rp-toc__row--in': row.inside, 'rp-toc__row--un': !row.card.name }" :aria-expanded="opened.has(row.card.id)"
                    :title="cardName(row.card)" @click="toggle(row.card.id)">
              <span class="rp-toc__turn" :class="{ 'rp-toc__turn--shut': !opened.has(row.card.id) }"><Glyph name="down" /></span><span class="rp-toc__name ui-one">{{ cardName(row.card) }}</span>
              <span class="rp-toc__count">{{ progressText(cardProgress(row.card)) }}</span></button>
            <template v-if="opened.has(row.card.id)">
              <button v-for="p in flattenToc([row.card])" :key="p.key" type="button" class="rp-toc__row rp-toc__row--chapter"
                      :class="{ 'rp-toc__row--in': row.inside, 'rp-toc__row--on': p.key === page.key, 'rp-toc__row--gap': p.kind === 'gap' }"
                      :aria-current="p.key === page.key ? 'page' : null" :title="pageTitle(p)" @click="$emit('go', p.key)">
                <span class="rp-toc__no ui-num">{{ p.kind === 'chapter' ? p.chapter.no ?? p.chapter.card_no : '' }}</span>
                <span class="rp-toc__name ui-one">{{ p.kind === 'chapter' ? p.chapter.title || chapterNo(p.chapter) : pageTitle(p) }}</span><span v-if="p.key === page.key" class="rp-here">{{ COMMON.current }}</span></button>
            </template>
          </template>
        </template>
      </div>
    </aside>`,
};
