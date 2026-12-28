// 一行一个：名字、什么时候用、分类，点了看全文。右边放什么由外面给
export default {
  props: { skill: { type: Object, required: true }, category: { type: String, default: "" }, off: Boolean, fresh: Boolean },
  emits: ["open"],
  template: `
    <div class="sk-row" :class="{ 'sk-row--off': off, 'sk-row--fresh': fresh }">
      <button type="button" class="sk-row__main" :title="skill.name" @click="$emit('open')">
        <span class="sk-row__text"><b class="ui-one">{{ skill.name }}</b><span class="ui-one">{{ skill.when }}</span></span>
        <small v-if="category" class="ui-one">{{ category }}</small></button>
      <slot />
    </div>`,
};
