import { computed, inject, nextTick, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";

// 打「/」弹出来的清单，贴在输入框上面。键盘归输入框管（SkillInput.js），这里只画、只收点按。
export default {
  props: {
    shelf: { type: Object, required: true }, // { data, error, load }，见 app/skills.js
    rows: { type: Array, required: true },
    active: { type: Number, required: true }, // 键盘停在第几行
    listId: { type: String, required: true },
  },
  emits: ["pick", "leave"],
  setup(props, { emit }) {
    const box = ref(null);
    watch(() => [props.active, props.rows], async () => {
      await nextTick();
      box.value?.querySelector(".ch-sk__row--on")?.scrollIntoView({ block: "nearest" });
    });
    // 没有能选的：在读、没读出来、一个没装、装了都停着，各说各的
    const none = computed(() => {
      const { data, error } = props.shelf;
      if (!data) return error ? { text: error, go: COMMON.retry } : { text: COMMON.loading };
      return data.skills.length ? { text: SKILLS.allOff, go: SKILLS.goTurnOn, away: true } : { text: SKILLS.empty, go: SKILLS.goAdd, away: true };
    });
    const openSettings = inject("openSettings", null);
    function act() {
      if (!none.value.away) return props.shelf.load();
      emit("leave");
      openSettings?.("skills");
    }
    return { box, none, act, SKILLS };
  },
  template: `
    <div ref="box" class="ch-sk" data-scroll="list" @mousedown.prevent>
      <div v-if="rows.length" :id="listId" role="listbox" :aria-label="SKILLS.title">
        <button v-for="(s, i) in rows" :id="listId + '-' + i" :key="s.id" type="button" role="option" tabindex="-1" class="ch-sk__row" :class="{ 'ch-sk__row--on': i === active }" :aria-selected="i === active" @click="$emit('pick', s)">
          <b class="ui-one" :title="s.name">{{ s.name }}</b><span class="ui-one" :title="s.when">{{ s.when }}</span></button></div>
      <div v-else class="ch-sk__none"><span>{{ none.text }}</span><button v-if="none.go" type="button" @click="act">{{ none.go }}</button></div>
    </div>`,
};
