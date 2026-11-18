import { computed, ref } from "vue";
import { errorText } from "../api.js";
import EditableText from "./EditableText.js";

// 聚焦页里的一类"变化"列表：kind 是 plot（转折点：内容 + 铺垫标记）或 person（人物状态变化：谁、变化前 → 变化后）。
// 每条都能改所在的章、改文字、删除；只有转折点能在这里新增（add 给了才有"＋ 加转折点"）。
// 改和删都交给上层（save / remove 返回 Promise），这里只管显示和就地报错。
export default {
  components: { EditableText },
  props: {
    kind: { type: String, required: true },
    shifts: { type: Array, required: true }, // 这张卡的全部变化，这里只取 kind 对得上的
    chapters: { type: Array, required: true }, // [{id, position}]，"所在的章"的候选
    people: { type: Object, default: () => ({}) }, // 人物 id -> 名字
    disabled: Boolean, // 正在写章：结构不能改
    save: { type: Function, required: true }, // (shiftId, fields) => Promise
    remove: { type: Function, required: true }, // (shiftId) => Promise
    add: Function, // () => Promise
  },
  setup(props) {
    const mine = computed(() => props.shifts.filter((s) => s.kind === props.kind));
    const error = ref("");
    // 下拉、标记、删除没有自己的出错位置：错误显示在列表下面
    async function run(action) {
      error.value = "";
      try {
        await action();
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const nameOf = (s) => props.people[s.person_id] ?? "（人物已删除）";
    return { mine, error, run, nameOf };
  },
  template: `
    <div class="fshifts">
      <ul v-if="mine.length" class="fshifts__list">
        <li v-for="s in mine" :key="s.id" class="fshift">
          <select class="fshift__chapter" :value="s.chapter_id ?? ''" :disabled="disabled" aria-label="所在的章"
                  @change="run(() => save(s.id, { chapter_id: $event.target.value || null }))">
            <option value="">没有对应的章</option>
            <option v-for="c in chapters" :key="c.id" :value="c.id">第 {{ c.position }} 章</option>
          </select>
          <template v-if="kind === 'plot'">
            <button type="button" class="fshift__tag lit" :class="{ 'fshift__tag--on': s.tag }" :aria-pressed="!!s.tag" :disabled="disabled"
                    title="标成铺垫：这一章先埋着，后面才兑现" @click="run(() => save(s.id, { tag: s.tag ? '' : '铺垫' }))">铺垫</button>
            <EditableText class="fshift__text" :value="s.content" label="转折点内容" placeholder="点这里写这个转折点" :readonly="disabled" :save="(t) => save(s.id, { content: t })" />
          </template>
          <template v-else>
            <span class="fshift__who">{{ nameOf(s) }}</span>
            <EditableText class="fshift__text" :value="s.before" label="变化前" placeholder="变化前" :readonly="disabled" :save="(t) => save(s.id, { before: t })" />
            <span class="fshift__arrow" aria-hidden="true">→</span>
            <EditableText class="fshift__text" :value="s.after" label="变化后" placeholder="变化后" :readonly="disabled" :save="(t) => save(s.id, { after: t })" />
          </template>
          <button type="button" class="fshift__x lit" :disabled="disabled" aria-label="删除这一条" title="删除这一条" @click="run(() => remove(s.id))">×</button>
        </li>
      </ul>
      <p v-else-if="!add" class="fshifts__none">没有。</p>
      <button v-if="add" type="button" class="items__add lit fshifts__add" :disabled="disabled" @click="run(add)">＋ 加转折点</button>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </div>`,
};
