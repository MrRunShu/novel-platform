// 一行一个：名字、什么时候用、分类，点了看全文。右边放什么由外面给，每一行一样宽，上下才对得齐。
// 分类只给看的用 category；能在这里改的放进 category 插槽
export default {
  props: { skill: { type: Object, required: true }, category: { type: String, default: "" }, off: Boolean, fresh: Boolean },
  emits: ["open"],
  template: `
    <div class="sk-row" :class="{ 'sk-row--off': off, 'sk-row--fresh': fresh }">
      <button type="button" class="sk-row__main" :title="skill.name" @click="$emit('open')">
        <span class="sk-row__text"><b class="ui-one">{{ skill.name }}</b><span class="ui-one">{{ skill.when }}</span></span>
        <small v-if="category" class="ui-one">{{ category }}</small></button>
      <div v-if="$slots.category" class="sk-row__cat"><slot name="category" /></div>
      <div class="sk-row__act"><slot /></div>
    </div>`,
};
