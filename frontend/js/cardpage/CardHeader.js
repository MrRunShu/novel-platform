import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, Glyph, Popover, refOf } from "../ui/index.js";
import { HEAD } from "./labels.js";

// 故事卡页的页头：两行。第一行书名、换卡、卡名（点了出故事卡列表）、改名、收起；第二行阶段、进度、待处理件数。
// 只画和交出意图：换卡（go，带引用）、新建、收起都是事件；改名是 rename(新名字) => Promise。
export default {
  components: { EditInPlace, Glyph, Popover },
  props: {
    card: { type: Object, required: true }, // { id, name, label（没起名时怎么叫）, bookName, phase, prevId, nextId }
    cards: { type: Array, default: () => [] }, // 列表里的故事卡：[{ id, name, phase }]
    progress: { type: String, default: "" }, // 「已写 14／20 章」
    todoCount: { type: Number, default: 0 },
    rename: { type: Function, required: true },
    closable: Boolean,
  },
  emits: ["go", "new-card", "close", "todo"],
  setup(props, { emit }) {
    const listOpen = ref(false);
    const title = computed(() => props.card.name || props.card.label);
    const pick = (id) => {
      listOpen.value = false;
      if (id !== props.card.id) emit("go", refOf("card", id));
    };
    const create = () => {
      listOpen.value = false;
      emit("new-card");
    };
    return { listOpen, title, pick, create, refOf, COMMON, HEAD };
  },
  template: `
    <header class="cp-head">
      <div class="cp-head__row">
        <span class="cp-head__book ui-one" :title="card.bookName">{{ card.bookName }}</span><span class="cp-head__slash" aria-hidden="true">/</span>
        <button type="button" class="ui-arr" :disabled="!card.prevId" :aria-label="HEAD.prev" :title="card.prevId ? HEAD.prev : HEAD.noPrev" @click="$emit('go', refOf('card', card.prevId))">‹</button>
        <EditInPlace ref="name" class="cp-head__rename" :keep="refOf('card', card.id) + '/name'" :value="card.name || ''" :label="COMMON.cardName" :placeholder="COMMON.unnamed" :save="rename" :max="40" work><template #view>
        <Popover class="cp-head__pick" :open="listOpen" :width="380" :max-height="420" :label="HEAD.cards" @close="listOpen = false">
          <template #trigger>
            <button type="button" class="cp-head__name" :aria-expanded="listOpen" :title="title" @click="listOpen = !listOpen"><span class="ui-one">{{ title }}</span><Glyph name="down" /></button>
          </template>
          <span class="ui-pop__hint">{{ HEAD.cards }}</span>
          <div class="cp-head__cards" data-scroll="list">
            <button v-for="c in cards" :key="c.id" type="button" class="ui-row" :class="{ 'ui-row--on': c.id === card.id }" @click="pick(c.id)">
              <span class="ui-serif ui-one">{{ c.name }}</span><span class="cp-head__cardphase">{{ HEAD.phase[c.phase] || '' }}</span></button>
          </div>
          <button type="button" class="ui-row ui-row--act" @click="create">{{ HEAD.newCard }}</button>
        </Popover></template></EditInPlace>
        <button type="button" class="ui-arr" :disabled="!card.nextId" :aria-label="HEAD.next" :title="card.nextId ? HEAD.next : HEAD.noNext" @click="$emit('go', refOf('card', card.nextId))">›</button>
        <button type="button" class="ui-icon" :aria-label="COMMON.rename" :title="COMMON.rename" @click="$refs.name.edit()"><Glyph name="edit" /></button>
        <span class="ui-sp"></span>
        <button v-if="closable" type="button" class="ui-icon cp-head__close" :aria-label="HEAD.close" :title="HEAD.close" @click="$emit('close')"><Glyph name="close" /></button>
      </div>
      <div class="cp-head__row cp-head__row--meta">
        <span class="cp-head__phase">{{ HEAD.phase[card.phase] || '' }}</span><span class="cp-head__progress">{{ progress }}</span>
        <span class="ui-sp"></span>
        <button v-if="todoCount > 0" type="button" class="ui-lk ui-lk--s cp-head__todo" @click="$emit('todo')"><i class="cp-dot" aria-hidden="true"></i>{{ HEAD.todo(todoCount) }}</button>
      </div>
    </header>`,
};
