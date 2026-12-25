import { COMMON, REMOVE } from "../labels/base.js";
import Dialog from "./Dialog.js";
import FormActs from "./FormActs.js";
import { useTask } from "./useTask.js";

// 做之前先问一句：什么跟着没、什么不动。全部的删除都用它；换模板、撤销升级这类换个说法也用它。
// work 是点了以后要做的事（返回 Promise）：做的时候按钮变灰，失败把原因写在这里，成了发 done。
export default {
  components: { Dialog, FormActs },
  props: {
    title: { type: String, required: true }, // 例：删除「欠债三亿的冒险者」？
    gone: { type: String, required: true },
    goneLabel: { type: String, default: REMOVE.gone },
    kept: { type: String, default: "" },
    note: { type: String, default: REMOVE.undo }, // 删书、卷、故事卡、章要写 REMOVE.final：删了就没了
    action: { type: String, required: true }, // 按钮上的字
    plain: Boolean, // 不是删除：按钮不用红的
    work: { type: Function, required: true },
  },
  emits: ["done", "cancel"],
  setup(props, { emit }) {
    const { busy, error, run } = useTask();
    const go = async () => (await run(props.work)) && emit("done");
    return { busy, error, go, COMMON, REMOVE };
  },
  template: `
    <Dialog :title="title" :width="460" work alert @close="!busy && $emit('cancel')">
      <div class="fm-kv"><span class="fm-kv__k fm-kv__k--gone">{{ goneLabel }}</span><span class="fm-kv__v">{{ gone }}</span></div>
      <div v-if="kept" class="fm-kv"><span class="fm-kv__k fm-kv__k--kept">{{ REMOVE.kept }}</span><span class="fm-kv__v">{{ kept }}</span></div>
      <div class="fm-hint">{{ note }}</div>
      <FormActs :submit="action" :busy-text="COMMON.busy" :look="plain ? 'b1' : 'del'" :busy="busy" :error="error" @submit="go" @cancel="$emit('cancel')" />
    </Dialog>`,
};
