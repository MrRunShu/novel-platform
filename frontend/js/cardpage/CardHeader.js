import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, Glyph, Popover, refOf } from "../ui/index.js";
import { HEAD } from "./labels.js";

// 故事卡页的页头，一行：书名 / 卡名（点了出菜单：换卡、新建、改名、删除）、改名、上一张、下一张、写到哪了、等你定几件。
// 只画和交出意图：换卡（go，带引用）、新建、删除、看等他定的、收起都是事件；改名是 rename(新名字) => Promise。
export default {
  components: { EditInPlace, Glyph, Popover },
  props: {
    card: { type: Object, required: true }, // { id, name, label（没起名时怎么叫）, bookName, prevId, nextId, finished }
    cards: { type: Array, default: () => [] }, // 菜单里的故事卡：[{ id, name }]
    written: { type: Number, default: 0 }, // 写完了几章
    started: Boolean, // 定过阶段卡没有
    todoCount: { type: Number, default: 0 },
    rename: { type: Function, required: true },
    closable: Boolean,
  },
  emits: ["go", "new-card", "remove-card", "close", "todo"],
  setup(props, { emit }) {
    const open = ref(false);
    const field = ref(null);
    const title = computed(() => props.card.name || props.card.label);
    const status = computed(() => (props.card.finished ? HEAD.done(props.written) : props.started || props.written ? HEAD.writing(props.written) : HEAD.empty));
    const doing = {
      card: (id) => id !== props.card.id && emit("go", refOf("card", id)),
      add: () => emit("new-card"),
      rename: () => field.value.edit(),
      remove: () => emit("remove-card"),
    };
    const pick = (what, id) => ((open.value = false), doing[what](id));
    return { open, field, title, status, pick, refOf, COMMON, HEAD };
  },
  template: `
    <header class="cp-head">
      <span class="cp-head__book ui-one" :title="card.bookName">{{ card.bookName }}</span><span class="cp-head__slash" aria-hidden="true">/</span>
      <EditInPlace ref="field" class="cp-head__rename" :keep="refOf('card', card.id) + '/name'" :value="card.name || ''" :label="COMMON.cardName" :placeholder="COMMON.unnamed" :save="rename" :max="40" buttons work><template #view="{ edit }">
        <Popover class="cp-head__pick" :open="open" :width="300" menu :label="HEAD.cards" @close="open = false">
          <template #trigger>
            <button type="button" class="cp-head__name" :class="{ 'cp-head__name--un': !card.name }" :aria-expanded="open" :title="title + ' · ' + HEAD.switchTip" @click="open = !open"><span class="ui-one">{{ title }}</span><Glyph name="down" :size="14" /></button>
          </template>
          <span class="ui-pop__hint">{{ HEAD.cards }}</span>
          <div class="cp-head__cards" data-scroll="list">
            <button v-for="c in cards" :key="c.id" type="button" class="ui-row cp-head__row" :class="{ 'ui-row--on': c.id === card.id }" :title="c.name" @click="pick('card', c.id)"><span class="ui-serif ui-one">{{ c.name }}</span></button>
          </div>
          <button type="button" class="ui-row ui-row--act cp-head__row" @click="pick('add')">{{ HEAD.newCard }}</button>
          <i class="ui-hr" aria-hidden="true"></i>
          <button type="button" class="ui-row cp-head__row" @click="pick('rename')">{{ COMMON.rename }}</button>
          <button type="button" class="ui-row cp-head__row cp-head__row--del" @click="pick('remove')">{{ HEAD.remove }}</button>
        </Popover>
        <button type="button" class="cp-ib" :aria-label="COMMON.rename" :title="COMMON.rename" @click="edit"><Glyph name="edit" :size="15" /></button></template></EditInPlace>
      <button type="button" class="cp-ib" :disabled="!card.prevId" :aria-label="HEAD.prev" :title="card.prevId ? HEAD.prev : HEAD.noPrev" @click="$emit('go', refOf('card', card.prevId))"><Glyph name="left" /></button>
      <button type="button" class="cp-ib" :disabled="!card.nextId" :aria-label="HEAD.next" :title="card.nextId ? HEAD.next : HEAD.noNext" @click="$emit('go', refOf('card', card.nextId))"><Glyph name="right" /></button>
      <span class="cp-head__status">{{ status }}</span>
      <span class="ui-sp"></span>
      <button v-if="started || todoCount" type="button" class="cp-head__todo" :class="{ 'cp-head__todo--none': !todoCount }" :title="HEAD.todoTip(todoCount)" @click="$emit('todo')"><i aria-hidden="true"></i>{{ HEAD.todo(todoCount) }}</button>
      <button v-if="closable" type="button" class="cp-ib cp-head__close" :aria-label="HEAD.close" :title="HEAD.close" @click="$emit('close')"><Glyph name="close" /></button>
    </header>`,
};
