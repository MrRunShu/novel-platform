import { computed, nextTick, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";
import { useTask } from "../ui/index.js";
import CategoryPick from "./CategoryPick.js";
import { choices, named } from "./model.js";
import Recommended from "./Recommended.js";
import SkillRow from "./SkillRow.js";

const ICONS = {
  file: "M2.5 5.5A1.5 1.5 0 0 1 4 4h3l1.5 1.8H14a1.5 1.5 0 0 1 1.5 1.5v5.2A1.5 1.5 0 0 1 14 14H4a1.5 1.5 0 0 1-1.500-1.500z",
  link: "M7.6 10.4a3 3 0 0 0 4.2 0l2.300-2.300a3 3 0 0 0-4.200-4.200l-.9.9M10.400 7.600a3 3 0 0 0-4.200 0l-2.300 2.300a3 3 0 0 0 4.200 4.200l.9-.9",
  pen: "M11.8 3.4l2.8 2.8L6.4 14.4l-3.400.6.6-3.400z",
};
const Icon = {
  props: { name: { type: String, required: true } },
  setup: () => ({ ICONS }),
  template: `<svg class="sk-way__icon" width="18" height="18" viewBox="0 0 18 18" aria-hidden="true"><path :d="ICONS[name]" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>`,
};

// 添加：选文件、贴链接、自己写。读出来只有一个就直接看它的全文，好几个就列在下面；读不了的写清原因。没在看读出来的那几个时，下面是推荐。
// state 是 { linking 正在贴链接, url, looked 读出来的那一份, done 其中装过的 { 第几个: 装好以后的 id }, category 推荐正看着哪一类 }，去看了全文再回来还在。
export default {
  components: { CategoryPick, Icon, Recommended, SkillRow },
  props: {
    state: { type: Object, required: true },
    shelf: { type: Object, required: true }, // 见 app/skills.js 的 skills.data
    look: { type: Function, required: true }, // 见 app/skills.js
    install: { type: Function, required: true }, // (读出来的那一份, 其中的这一个) => Promise
    saving: { type: Set, required: true }, // 见 SkillList.js
  },
  emits: ["open", "write", "sort"],
  setup(props, { emit }) {
    const { busy, error, run, clear } = useTask();
    const url = ref(null);
    const linkButton = ref(null);
    let turn = 0; // 读到一半点了取消，晚到的结果不要了
    async function read(source) {
      const mine = ++turn;
      props.state.looked = null;
      const seen = await run(async () => {
        try {
          return await props.look(source);
        } catch (e) {
          throw mine === turn ? e : Object.assign(e, { quiet: true });
        }
      }, "read");
      if (!seen || mine !== turn) return;
      Object.assign(props.state, { looked: seen, done: {} });
      if (seen.found.length === 1 && !seen.bad.length) emit("open", seen, seen.found[0]);
    }
    function onFiles(e) {
      const files = [...e.target.files];
      e.target.value = ""; // 同一份改过再选一次，也要有反应
      if (files.length) read({ files });
    }
    async function openLink() {
      clear();
      Object.assign(props.state, { linking: true, url: "", looked: null });
      await nextTick();
      url.value.focus();
    }
    async function closeLink() {
      turn++;
      clear();
      Object.assign(props.state, { linking: false, looked: null });
      await nextTick();
      linkButton.value.focus();
    }
    const readLink = () => props.state.url.trim() && busy.value !== "read" && read({ url: props.state.url.trim() });
    const onEnter = (e) => !e.isComposing && e.keyCode !== 229 && readLink();
    const options = computed(() => choices(props.shelf));
    const added = (found) => props.shelf.skills.find((x) => x.id === props.state.done[found.n]); // 装好以后的样子
    // 要他看着改、会换掉原来的，都先去看全文，不在这里一下装上
    const ready = (found) => found.when && !found.notes.length && !named(props.shelf.skills, found.name);
    const put = (found) => run(() => props.install(props.state.looked, found), "add");
    // 推荐的也先读一遍，和选文件是同一条路
    const openPack = ({ id }) => run(async () => props.look({ recommended: id }).then((seen) => emit("open", seen, seen.found[0])), "open");
    const addPack = ({ id }) => run(async () => props.look({ recommended: id }).then((seen) => props.install(seen, seen.found[0])), "add");
    return { busy, error, url, linkButton, onFiles, openLink, closeLink, readLink, onEnter, ready, options, added, put, openPack, addPack, COMMON, SKILLS };
  },
  template: `
    <div class="sk-body">
      <p v-if="!shelf.skills.length" class="sk-intro">{{ SKILLS.intro }}</p>
      <div v-else class="sk-title"><b>{{ SKILLS.addTitle }}</b></div>
      <div class="sk-f sk-f--fixed">
        <div v-if="state.linking" class="sk-link"><input ref="url" v-model="state.url" type="text" class="sk-in" placeholder="https://" :aria-label="SKILLS.link" :disabled="busy === 'read'" @keydown.enter="onEnter" @keydown.esc.prevent.stop="closeLink">
          <button type="button" class="ui-b1" :disabled="busy === 'read' || !state.url.trim()" @click="readLink">{{ busy === 'read' ? SKILLS.reading : SKILLS.read }}</button>
          <button type="button" class="ui-b2" @click="closeLink">{{ COMMON.cancel }}</button></div>
        <div v-else class="sk-ways">
          <div class="sk-way sk-way--file">
            <label class="sk-way__main" :title="SKILLS.pickFileTip"><Icon name="file" /><span class="ui-one">{{ busy === 'read' ? SKILLS.reading : SKILLS.pickFile }}</span><input type="file" class="sk-hide" accept=".md,.zip" :aria-label="SKILLS.pickFile" :disabled="!!busy" @change="onFiles"></label>
            <label class="sk-way__folder"><span>{{ SKILLS.pickFolder }}</span><input type="file" class="sk-hide" webkitdirectory :aria-label="SKILLS.pickFolder" :disabled="!!busy" @change="onFiles"></label></div>
          <button ref="linkButton" type="button" class="sk-way" :disabled="!!busy" @click="openLink"><Icon name="link" /><span class="ui-one">{{ SKILLS.pasteLink }}</span></button>
          <button type="button" class="sk-way" :disabled="!!busy" @click="$emit('write')"><Icon name="pen" /><span class="ui-one">{{ SKILLS.write }}</span></button></div>
        <div v-if="error" class="sk-err" role="alert">{{ error }}</div>
      </div>
      <Recommended v-if="!state.looked && shelf.recommended.length" :shelf="shelf" :shown="state" :busy="!!busy" @open="openPack" @add="addPack" />
      <div v-if="state.looked" class="sk-found" data-scroll="list">
        <div class="sk-f"><span class="sk-f__label">{{ SKILLS.found(state.looked.found.length) }}</span>
          <div class="sk-list">
            <SkillRow v-for="f in state.looked.found" :key="f.n" :skill="f" @open="$emit('open', state.looked, f)">
              <template v-if="added(f)" #category><CategoryPick chip :name="added(f).name" :options="options" :model-value="added(f).category" :sorting="shelf.sorting.includes(added(f).id)" :busy="saving.has(added(f).id)" @update:model-value="$emit('sort', added(f), $event)" /></template>
              <em v-if="f.n in state.done" class="sk-row__done">{{ SKILLS.added }}</em>
              <button v-else-if="ready(f)" type="button" class="ui-lk ui-lk--s" :disabled="!!busy" :aria-label="SKILLS.add + f.name" @click="put(f)">{{ SKILLS.add }}</button>
              <button v-else type="button" class="ui-lk ui-lk--s" :aria-label="SKILLS.open + f.name" @click="$emit('open', state.looked, f)">{{ SKILLS.open }}</button></SkillRow></div></div>
        <div v-if="state.looked.bad.length" class="sk-f"><span class="sk-f__label">{{ SKILLS.bad(state.looked.bad.length) }}</span>
          <div class="sk-list"><div v-for="(b, i) in state.looked.bad" :key="i" class="sk-bad"><b>{{ b.name }}</b><span>{{ b.why }}</span></div></div></div>
      </div>
    </div>`,
};
