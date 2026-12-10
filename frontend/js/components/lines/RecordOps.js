import PopMenu from "../PopMenu.js";
import { findCardVolume } from "../../cardVolume.js";
import { LINES } from "../../labels.js";
import { cardRoute } from "../../nodes.js";
import { useRouter } from "vue-router";

// 一条线上的记录悬停时露出的两样：去那一章、"⋯"菜单（线的关系：相撞、汇流、开启新线；编辑）。菜单选了什么由父组件决定（emit act）。
// 开启新线只有收了这条线的记录才有；删掉在菜单最下面。
export default {
  components: { PopMenu },
  props: {
    novelId: { type: String, required: true },
    record: { type: Object, required: true },
  },
  emits: ["act"],
  setup(props, { emit }) {
    const router = useRouter();
    // 记录只记着卡和章的 id，卡页的路由要卷 id：查一次
    async function goChapter() {
      const { card_id: card, chapter_id: chapter } = props.record;
      const vol = await findCardVolume(props.novelId, card).catch(() => null);
      if (!vol) return; // 卡已经删了：记录里只剩快照，没有地方可去
      router.push(`${cardRoute(props.novelId, vol, card)}${chapter ? `?chapter=${encodeURIComponent(chapter)}` : ""}`);
    }
    const pick = (close, type) => {
      close();
      emit("act", type);
    };
    return { goChapter, pick, LINES };
  },
  template: `
    <span class="rec-ops">
      <button v-if="record.card_id" type="button" class="lkb" @click.stop="goChapter">{{ LINES.goChapter }}</button>
      <span v-else-if="record.chapter_gone" class="rec-ops__gone">{{ LINES.chapterGone }}</span>
      <PopMenu align="right" :width="190" down menu>
        <template #trigger="{ toggle, open }">
          <button type="button" class="soft-btn rec-ops__more" aria-haspopup="menu" :aria-expanded="open" :aria-label="LINES.recMore" @click.stop="toggle">⋯</button>
        </template>
        <template #default="{ close }">
          <span class="pop__group">{{ LINES.relation }}</span>
          <button type="button" role="menuitem" class="pop__item" @click="pick(close, 'clash')">{{ LINES.clashMenu }}</button>
          <button type="button" role="menuitem" class="pop__item" @click="pick(close, 'join')">{{ LINES.flow }}</button>
          <button v-if="record.closes_line" type="button" role="menuitem" class="pop__item" @click="pick(close, 'spawn')">{{ LINES.spawn }}</button>
          <span class="pop__sep"></span>
          <span class="pop__group">{{ LINES.edit }}</span>
          <button type="button" role="menuitem" class="pop__item" @click="pick(close, 'marks')">{{ LINES.setMarks }}</button>
          <button type="button" role="menuitem" class="pop__item" @click="pick(close, 'move')">{{ LINES.move }}</button>
          <button type="button" role="menuitem" class="pop__item pop__item--delete" @click="pick(close, 'drop')">{{ LINES.drop }}</button>
        </template>
      </PopMenu>
    </span>`,
};
