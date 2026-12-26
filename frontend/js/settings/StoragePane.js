import { ref } from "vue";
import { COMMON } from "../labels/base.js";
import { STORAGE } from "../labels/settings.js";
import { ResultMark } from "../ui/index.js";

// 设置里的「存储」页：书放在哪，换一个文件夹。storage、change 的形状见 app/storage.js；这里只画和往外说。
export default {
  components: { ResultMark },
  props: {
    storage: { type: Object, required: true },
    change: { type: Object, required: true },
  },
  emits: ["open-folder", "pick-folder", "give-folder", "move-books", "keep-folder"],
  setup: () => ({ path: ref(""), COMMON, STORAGE }),
  template: `
    <div class="st-body st-body--one">
      <div class="st-f"><span class="st-f__label">{{ STORAGE.dir }}</span>
        <div class="st-key st-key--saved"><code class="st-key__path" :title="storage.dir">{{ storage.dir }}</code><span class="ui-sp"></span>
          <button type="button" class="ui-lk" :disabled="!!storage.problem" @click="$emit('open-folder')">{{ COMMON.openFolder }}</button>
          <button type="button" class="ui-lk" :disabled="storage.fixed || !!change.busy" @click="$emit('pick-folder')">{{ STORAGE.change }}</button></div></div>
      <div v-if="storage.fixed" class="st-note">{{ STORAGE.fixed }}</div>
      <div v-if="storage.problem" class="st-err" role="alert">{{ storage.problem }}</div>

      <form v-if="change.paste" class="st-f" @submit.prevent="$emit('give-folder', path)"><span class="st-f__label">{{ STORAGE.paste }}</span>
        <div class="st-search"><input v-model="path" class="ui-in" type="text" :aria-label="STORAGE.path" :placeholder="STORAGE.example">
          <button type="submit" class="ui-b1" :disabled="!path.trim() || !!change.busy">{{ STORAGE.use }}</button>
          <button type="button" class="ui-b2" :disabled="!!change.busy" @click="$emit('keep-folder')">{{ COMMON.cancel }}</button></div></form>

      <div v-if="change.target" class="st-ask st-ask--wrap"><span>{{ STORAGE.ask(change.target) }}</span>
        <button type="button" class="ui-b1 ui-b1--s" :disabled="!!change.busy" @click="$emit('move-books', true)">{{ STORAGE.copy }}</button>
        <button type="button" class="ui-b2 ui-b2--s" :disabled="!!change.busy" @click="$emit('move-books', false)">{{ STORAGE.leave }}</button>
        <button type="button" class="ui-b2 ui-b2--s" :disabled="!!change.busy" @click="$emit('keep-folder')">{{ COMMON.cancel }}</button></div>

      <div v-if="change.busy" class="st-note" role="status">{{ STORAGE.busy[change.busy] }}</div>
      <div v-if="change.error" class="st-err" role="alert">{{ change.error }}</div>
      <div v-if="change.done && !change.busy" class="st-done" role="status"><ResultMark kind="ok" /><span>{{ STORAGE.done(change.done) }}</span></div>
      <div class="st-note">{{ STORAGE.note }}</div>
    </div>`,
};
