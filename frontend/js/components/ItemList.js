// "一行摘要、点开进入、底部＋新增" 的子项列表：派系的人物、类别下的设定、故事卡下的章都用它。
// item.tags 里的项是字符串，或 {text, kind}（kind：ai / mine，给"AI 写的""你改过"上色）；item.meta 是名字旁的一小段灰字（字数）；
// item.paper 让这一行用稿纸色（章）。
// 点＋新增后，父级把 adding 设为 true，并在 form 插槽里放表单。
export default {
  props: {
    items: { type: Array, required: true }, // [{key, title, tags, meta, summary, to, muted, paper}]
    title: { type: String, default: "" },
    addLabel: { type: String, default: "" },
    adding: { type: Boolean, default: false },
    emptyText: { type: String, default: "" },
    onAdd: Function,
  },
  template: `
    <section class="items">
      <span v-if="title" class="items__title">{{ title }}</span>
      <router-link v-for="it in items" :key="it.key" class="items__row lit" :class="{ 'items__row--muted': it.muted, 'items__row--paper': it.paper }"
                   :to="it.to" :aria-label="'打开' + it.title">
        <span class="items__name">{{ it.title }}</span>
        <span v-for="t in it.tags ?? []" :key="t.text ?? t" class="pill-tag" :class="t.kind && 'pill-tag--' + t.kind">{{ t.text ?? t }}</span>
        <span v-if="it.meta" class="items__meta">{{ it.meta }}</span>
        <span class="items__summary">{{ it.summary }}</span>
      </router-link>
      <div v-if="!items.length && emptyText" class="items__empty">{{ emptyText }}</div>
      <slot v-if="adding" name="form" />
      <button v-else-if="addLabel" type="button" class="items__add lit" @click="onAdd">{{ addLabel }}</button>
    </section>`,
};
