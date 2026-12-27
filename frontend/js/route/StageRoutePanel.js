import { computed, ref, watch } from "vue";
import { STAGE_PANEL } from "../labels/stageRoute.js";
import { autoGrow } from "../autogrow.js";
import { KIND_KEYS, OTHERS_VIEW, cut } from "./stageStory.js";

// 图右边那一小块：说一章、一条插曲，或一张阶段卡。只看；能动手的只有最上面那条修改意见，写好了往外抛。
export default {
  directives: { autoGrow },
  props: {
    about: { type: Object, required: true }, // { type: "chapter" | "aside" | "stage", chapter?, aside?, stage? }
    story: { type: Object, required: true },
    lines: { type: Map, required: true },
    lastSeen: { type: Object, required: true }, // 人物引用 → { chapter_id, no }
  },
  emits: ["close", "chapter", "aside", "person", "read", "revise", "discuss"],
  setup(props, { emit }) {
    const say = ref("");
    const box = ref(null);
    const subject = computed(() => props.about.aside || props.about.chapter || props.about.stage);
    watch(() => subject.value.id, () => (say.value = ""));

    const chapterById = computed(() => new Map(props.story.chapters.map((c) => [c.id, c])));
    const item = computed(() => {
      const { type, chapter, aside } = props.about;
      if (type === "stage") return null;
      const one = aside || chapter;
      const closed = new Map(props.story.chapters.flatMap((c) => [...c.closes, ...c.asides.flatMap((q) => q.closes)].map((x) => [x.id, c.no])));
      return {
        one, chapter, aside,
        line: props.lines.get(one.lineId) || null,
        again: aside ? aside.again.map((id) => chapterById.value.get(id)).filter((c) => c?.state === "done") : [],
        plants: one.plants.map((x) => ({ ...x, closedAt: closed.get(x.id) || 0 })),
        stage: props.story.stages.find((s) => s.id === chapter.stageId),
      };
    });
    function send() {
      const text = say.value.trim();
      if (!text) return box.value.focus();
      emit("revise", { chapterId: props.about.chapter.id, asideId: props.about.aside?.id || "", text });
      say.value = "";
    }
    // 输入法选字时的回车不算提交
    const onEnter = (e) => {
      if (e.isComposing || e.shiftKey) return;
      e.preventDefault();
      send();
    };
    const discuss = () => {
      const { chapter, aside } = props.about;
      emit("discuss", { chapterId: chapter.id, asideId: aside?.id || "", text: aside ? aside.text : `${STAGE_PANEL.nth(chapter.no)} ${chapter.title}` });
    };
    const kind = (name) => "sr-k--" + (KIND_KEYS[name] || "daily");
    const word = (q, name) => (name === OTHERS_VIEW && q.viewpoint ? STAGE_PANEL.view(q.viewpoint) : name);
    return { say, box, item, send, onEnter, discuss, kind, word, cut, P: STAGE_PANEL, OTHERS_VIEW };
  },
  template: `
    <aside class="sr-panel" :aria-label="P.label">
      <header class="sr-panel__head">
        <template v-if="about.type === 'stage'"><span class="sr-no">{{ about.stage.no }}</span><div class="sr-panel__title sr-panel__title--one ui-serif">{{ about.stage.name }}</div></template>
        <div v-else-if="item.aside" class="sr-panel__name"><span v-for="k in item.aside.kinds" :key="k" class="sr-kind" :class="kind(k)"><i class="sr-mk"></i>{{ word(item.aside, k) }}</span><div class="sr-panel__title ui-serif" :data-tip="item.aside.content">{{ item.aside.text }}</div></div>
        <div v-else class="sr-panel__name"><span class="sr-muted">{{ P.nth(item.chapter.no) }}<template v-if="item.chapter.turning"> · <b class="sr-rust">{{ P.turn }}</b></template></span><span v-if="item.line" class="sr-lineword sr-lineword--head" :data-tip="P.line"><i :style="{ background: item.line.color }"></i>{{ item.line.name }}</span><div class="sr-panel__title sr-panel__title--one ui-serif" :data-tip="item.chapter.title">{{ item.chapter.title }}</div></div>
        <button type="button" class="sr-x" :data-tip="P.close" :aria-label="P.close" @click="$emit('close')"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 4 8 8M12 4l-8 8"/></svg></button>
      </header>

      <div v-if="item" class="sr-panel__body" data-scroll="text">
        <div v-if="item.chapter.turning && !item.aside" class="sr-choice">
          <div><span class="sr-muted">{{ P.choice }}</span><b class="ui-serif sr-rust">{{ item.chapter.choice || P.noChoice }}</b></div>
          <template v-if="item.chapter.options.length"><span class="sr-muted">{{ P.otherChoices }}</span>
            <div v-for="o in item.chapter.options" :key="o.text" class="sr-option"><b class="ui-serif">{{ o.text }}</b><small v-if="o.effect">{{ o.effect }}</small></div></template>
        </div>
        <div class="sr-warn">{{ item.aside ? P.asideWarn(item.chapter.no) : P.chapterWarn }}</div>
        <form class="sr-say" @submit.prevent="send">
          <textarea ref="box" v-model="say" v-auto-grow rows="1" :placeholder="item.aside ? P.asidePlaceholder : P.chapterPlaceholder" :aria-label="item.aside ? P.asidePlaceholder : P.chapterPlaceholder" @keydown.enter="onEnter"></textarea>
          <button type="submit" :data-tip="item.aside ? P.asideSubmit(item.chapter.no) : P.chapterSubmit" :aria-label="P.submit"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3M4 7l4-4 4 4"/></svg></button>
        </form>
        <dl class="sr-facts">
          <template v-if="item.aside">
            <template v-if="item.aside.kinds.includes(OTHERS_VIEW)"><dt>{{ P.viewpoint }}</dt><dd><b class="sr-k--away sr-kindword">{{ item.aside.viewpoint }}</b></dd></template>
            <dt>{{ P.chapter }}</dt><dd><button type="button" class="sr-link" @click="$emit('read', item.chapter.id)">{{ P.readChapter(item.chapter.no, cut(item.chapter.title, 9)) }}</button></dd>
          </template>
          <template v-else><dt>{{ P.body }}</dt><dd><button type="button" class="sr-link" @click="$emit('read', item.chapter.id)">{{ P.read }}</button></dd></template>
          <dt>{{ P.content }}</dt><dd class="ui-serif sr-pre">{{ item.one.content || P.empty }}</dd>
          <template v-if="item.aside || item.one.effect"><dt>{{ P.effect }}</dt><dd class="ui-serif sr-pre"><template v-if="item.one.effect">{{ item.one.effect }}</template><span v-else class="sr-muted">{{ P.none }}</span></dd></template>
          <template v-if="!item.aside && item.stage"><dt>{{ P.goal }}</dt><dd><b v-if="item.chapter.rise" class="sr-deep">{{ P.advanced }}</b><template v-else>{{ P.flat }}</template><div class="sr-facts__sub" :data-tip="item.stage.goal">{{ item.stage.goal }}</div></dd></template>
          <template v-if="item.aside"><dt>{{ P.again }}</dt><dd><button v-for="c in item.again" :key="c.id" type="button" class="sr-chip" @click="$emit('chapter', c.id)">{{ P.nth(c.no) }}</button><span v-if="!item.again.length" class="sr-muted">{{ P.notAgain }}</span></dd></template>
          <template v-else><dt>{{ P.asides }}</dt><dd><button v-for="q in item.chapter.asides" :key="q.id" type="button" class="sr-chip" :class="kind(q.kinds[0])" @click="$emit('aside', q.id, item.chapter.id)"><i class="sr-mk"></i>{{ cut(q.text, 10) }}</button><span v-if="!item.chapter.asides.length" class="sr-muted">{{ P.noAsides }}</span></dd></template>
          <dt>{{ P.people }}</dt><dd><button v-for="p in item.one.people" :key="p.ref" type="button" class="sr-chip" :data-tip="P.personTip(p.name, lastSeen[p.ref]?.no)" @click="$emit('person', p)">{{ p.name }}</button><span v-if="!item.one.people.length" class="sr-muted">{{ P.noPeople }}</span></dd>
          <template v-if="item.aside || item.plants.length || item.one.closes.length"><dt>{{ P.seeds }}</dt><dd>
            <div v-for="x in item.plants" :key="x.id"><span class="ui-serif">{{ P.planted(x.what) }}</span> · <template v-if="x.closedAt">{{ P.closedAt(x.closedAt) }}</template><b v-else class="sr-rust">{{ P.unclosed }}</b></div>
            <div v-for="x in item.one.closes" :key="'c' + x.id" class="ui-serif">{{ P.closes(x.what) }}</div>
            <span v-if="!item.plants.length && !item.one.closes.length" class="sr-muted">{{ P.noSeeds }}</span></dd></template>
          <template v-if="item.aside"><dt>{{ P.line }}</dt><dd><span v-if="item.line" class="sr-lineword"><i :style="{ background: item.line.color }"></i>{{ item.line.name }}</span><span v-else class="sr-muted">{{ P.noLine }}</span></dd></template>
        </dl>
        <div class="sr-panel__acts"><button type="button" class="sr-button" @click="discuss">{{ P.discuss }}</button></div>
      </div>

      <div v-else class="sr-panel__body" data-scroll="text">
        <dl class="sr-facts sr-facts--stage">
          <dt>{{ P.situation }}</dt><dd class="ui-serif">{{ about.stage.situation || P.empty }}</dd>
          <dt>{{ P.goal }}</dt><dd class="ui-serif">{{ about.stage.goal || P.empty }}</dd>
          <dt>{{ P.ending }}</dt><dd class="ui-serif">{{ about.stage.ending || P.empty }}</dd>
          <template v-if="about.stage.outcome"><dt>{{ P.outcome }}</dt><dd>{{ about.stage.outcome }}</dd></template>
          <dt>{{ P.pace }}</dt><dd>{{ about.stage.pace || P.empty }}</dd>
          <dt>{{ P.turn }}</dt><dd><div v-for="t in about.stage.turns" :key="t.text" class="sr-turnrow"><i class="sr-mk sr-mk--turn"></i><span class="ui-serif">{{ t.text }}</span></div>
            <span v-if="!about.stage.turns.length" class="sr-muted">{{ P.noTurns }}</span><div v-else-if="about.stage.turns.some((t) => !t.written)" class="sr-facts__sub">{{ P.turnPending }}</div></dd>
          <dt>{{ P.refs }}</dt><dd><span v-for="r in about.stage.refs" :key="r" class="sr-chip">{{ r }}</span><span v-if="!about.stage.refs.length" class="sr-muted">{{ P.noRefs }}</span></dd>
          <template v-if="about.stage.after"><dt>{{ P.changed }}</dt><dd><div class="sr-change ui-serif"><div><s>{{ P.before }}</s>{{ about.stage.before }}</div><span>→</span><div><s>{{ P.after }}</s>{{ about.stage.after }}</div></div></dd></template>
        </dl>
      </div>
    </aside>`,
};
