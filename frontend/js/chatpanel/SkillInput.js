import { computed, nextTick, onBeforeUnmount, onMounted, onUpdated, ref, watch } from "vue";
import { autoGrow } from "../autogrow.js";
import SkillPicker from "./SkillPicker.js";
import SkillTip from "./SkillTip.js";
import { matching, put, slashAt, split } from "./skillWords.js";

const LIST = "ch-sk-list";

// 说话的那一格。打「/」弹出 Skill 清单，选中的留在句子里标亮，对不上名字就不亮。
// 标亮的办法：输入框的字变透明，由垫在下面、排得一模一样的一层来画；没有要标亮的就不用那一层。
// 清单开着时上下键、回车、Tab、Esc 归它；别的时候回车是发送（enter），Shift+回车换行。输入法选字的键一概不算。
export default {
  components: { SkillPicker, SkillTip },
  directives: { autoGrow },
  props: {
    modelValue: { type: String, required: true },
    skills: { type: Object, default: null }, // { data, error, load }，见 app/skills.js；空是这里不用 Skill
    placeholder: String,
    label: String,
  },
  emits: ["update:modelValue", "enter"],
  setup(props, { emit, expose }) {
    const input = ref(null);
    const under = ref(null);
    const text = computed({ get: () => props.modelValue, set: (now) => emit("update:modelValue", now) });
    // 输入法选字时 v-model 不动，字却已经在框里了：画的那一层照框里的来
    const shown = ref(props.modelValue);
    const composing = ref(false); // 选字时有的输入法给那几个字铺底色，会盖住垫着的一层：这时让框自己把字画出来
    watch(text, (now) => {
      shown.value = now;
      if (now === input.value?.value) return;
      close(); // 不是打字改的：换了对话、发出去了。按过 Esc 的、刚挑好的都是上一句的事
      waved = -1;
      picked = null;
    });

    const all = computed(() => props.skills?.data?.skills || []);
    const usable = computed(() => all.value.filter((x) => x.on));
    const names = computed(() => usable.value.map((x) => x.name));
    const parts = computed(() => split(shown.value, names.value));
    const lit = computed(() => parts.value.some((x) => x.name));

    // 那一层和框对齐：框里出了滚动条就窄一截，滚到哪也跟着
    function align() {
      if (!under.value || !input.value) return;
      under.value.style.width = `${input.value.clientWidth}px`;
      under.value.scrollTop = input.value.scrollTop;
    }
    const sizes = new ResizeObserver(align);
    onMounted(() => sizes.observe(input.value));
    onUpdated(align);
    onBeforeUnmount(() => sizes.disconnect());

    // ---- 清单 ----
    const typing = ref(null); // 正打着的「/…」，见 slashAt
    const active = ref(0);
    let waved = -1; // 按过 Esc 的那个「/」在第几个字：接着打也不再弹
    let picked = null; // 刚挑好的 { from, name }：后面接着打的字不当成更长的名字
    const rows = computed(() => (typing.value ? matching(usable.value, typing.value) : []));
    const open = computed(() => !!typing.value && (rows.value.length > 0 || !typing.value.word)); // 打的是别的带「/」的话，不拦着
    const close = () => (typing.value = null);
    function look() {
      const el = input.value;
      let now = props.skills && el.selectionStart === el.selectionEnd ? slashAt(el.value, el.selectionStart, names.value) : null;
      if (now && now.from === picked?.from && now.word.startsWith(`${picked.name} `)) now = null;
      if (now?.from !== waved) waved = -1;
      if (now && now.from === waved) return close();
      if (now && !typing.value) props.skills.load(); // 别的窗口也许刚装了一个
      if (now?.word !== typing.value?.word) active.value = 0;
      typing.value = now;
    }
    function onInput(e) {
      shown.value = e.target.value;
      if (!e.isComposing) look();
    }
    const follow = () => typing.value && look(); // 光标挪走了

    // 用浏览器自己的「打字」放进去，Ctrl+Z 才退得回来
    function pick(skill) {
      const el = input.value;
      const { from, to, text: word } = put(el.value, typing.value, el.selectionStart, skill.name);
      picked = { from, name: skill.name };
      el.focus();
      el.setSelectionRange(from, to);
      if (document.execCommand("insertText", false, word)) return;
      el.setRangeText(word, from, to, "end");
      el.dispatchEvent(new Event("input", { bubbles: true }));
    }
    const step = (by) => (active.value = (active.value + by + rows.value.length) % rows.value.length);
    const keys = {
      ArrowDown: () => step(1),
      ArrowUp: () => step(-1),
      Enter: () => pick(rows.value[active.value] || rows.value[0]),
      Tab: () => pick(rows.value[active.value] || rows.value[0]),
    };
    function onKey(e) {
      if (e.isComposing || e.keyCode === 229) return;
      const act = open.value && (e.key === "Escape" ? () => ((waved = typing.value.from), close()) : rows.value.length && !e.shiftKey && keys[e.key]);
      if (act) {
        e.preventDefault();
        e.stopPropagation();
        act();
      } else if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        close();
        emit("enter");
      }
    }
    expose({ focus: async () => (await nextTick(), input.value.focus()) });
    return { input, under, text, composing, all, parts, lit, align, rows, active, open, close, onInput, follow, pick, onKey, LIST };
  },
  template: `
    <SkillTip :skills="all" class="ch-write">
      <div v-if="lit" ref="under" class="ch-write__under" aria-hidden="true"><template v-for="(p, i) in parts" :key="i"><b v-if="p.name" class="ch-skword" :data-skill="p.name">{{ p.text }}</b><template v-else>{{ p.text }}</template></template>&#8203;</div>
      <textarea ref="input" v-model="text" v-auto-grow class="ch-ta" :class="{ 'ch-ta--lit': lit && !composing }" rows="1" :placeholder="placeholder" :aria-label="label" role="combobox" aria-autocomplete="list" :aria-expanded="open" :aria-controls="open ? LIST : null"
                :aria-activedescendant="open && rows.length ? LIST + '-' + active : null" @input="onInput" @compositionstart="composing = true" @compositionend="composing = false" @keydown="onKey" @keyup="follow" @click="follow" @blur="close" @scroll.passive="align"></textarea></SkillTip>
    <SkillPicker v-if="open" :shelf="skills" :rows="rows" :active="active" :list-id="LIST" @pick="pick" @leave="close" />`,
};
