import { computed } from "vue";
import { useWorld } from "./context.js";

// 单独一颗两段胶囊（关联、归属、相关的线）。go 为假时只是标签。
export default {
  props: {
    refId: { type: String, default: "" }, // 引用；不给就用 head、name 直接写
    head: { type: String, default: "" }, // 盖掉引用自己的类别
    name: { type: String, default: "" },
    tip: { type: String, default: "" },
    still: Boolean, // 不能点
  },
  emits: ["open"],
  setup(props, { emit }) {
    const { book, openRef } = useWorld();
    const view = computed(() => {
      const hit = props.refId ? book.value.resolve(props.refId, props.name) : { name: props.name, head: props.head, gone: false };
      return { ...hit, head: hit.gone ? hit.head : props.head || hit.head };
    });
    const go = (e) => (props.refId ? openRef(props.refId, e) : emit("open"));
    return { view, go };
  },
  template: `
    <component :is="still ? 'span' : 'button'" :type="still ? null : 'button'" class="wp-ref wp-big" :class="{ 'wp-gone': view.gone, 'wp-still': still }"
               :disabled="still ? null : view.gone" :title="tip || view.head + ' ' + view.name" @click="!still && go($event)">
      <span class="wp-c1">{{ view.head }}</span><span class="wp-c2">{{ view.name }}</span></component>`,
};
