import { computed, nextTick, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { refOf } from "../ui/index.js";
import { useWorld } from "./context.js";
import { LATER, LIST, NAV, PAGE, SHEET } from "./labels.js";
import SmallDecide from "./SmallDecide.js";

const RULES_SHOWN = 4;
const BADGES_SHOWN = 2;

// 一张条目卡。八种样子（look）共用这一份内容，长相全在 css 里；历史（era）旁边另有往前、往后。点了抛 open（带小卡的位置，拿起动画用）。
export default {
  components: { SmallDecide },
  props: { entry: { type: Object, required: true }, kind: { type: Object, required: true }, index: { type: Number, required: true }, fresh: Boolean },
  emits: ["open"],
  setup(props) {
    const { book, readonly, opened, actions, attempt, busyRef } = useWorld();
    const view = computed(() => {
      const { entry, kind } = props;
      const b = book.value;
      const rules = entry.rules.filter((r) => !r.pending);
      const waiting = entry.rules.length - rules.length;
      const holders = kind.look === "thing" ? b.holdersOf(entry.id) : [];
      const names = entry.relations.map((r) => b.nameOf(r, PAGE.gone));
      let kick = "";
      if (kind.look === "file") kick = LIST.fileKick(kind.name);
      else if (kind.look === "law") kick = kind.builtin === "rules" ? NAV.rules : "";
      const number = String(props.index + 1).padStart(2, "0");
      return {
        kick,
        order: kind.look === "slab" ? LIST.ordinals[props.index] || String(props.index + 1) : number,
        one: b.plain(entry.one),
        rules: rules.slice(0, RULES_SHOWN).map((r) => ({ id: r.id, text: b.plain(r.text) })),
        extra: holders.length
          ? LIST.holders(holders.map(({ person, item }) => LIST.holder(person.name, item.value, item.unit, item.status)))
          : names.length ? LIST.relations(names) : "",
        // 卡脚放不下很多：要处理的在前，最多两枚，其余翻开看
        badges: [
          props.fresh && { cls: "wp-newtag", text: LIST.saved },
          entry.clash ? { cls: "wp-sug", text: LIST.clash } : waiting && { cls: "wp-sug", text: LIST.aiRules(waiting) },
          entry.later && { cls: "wp-fplan", text: LATER.title, tip: LIST.laterTip },
          entry.changes && { cls: "wp-chg", text: LIST.changed(entry.changes), tip: LIST.changedTip },
        ].filter(Boolean).slice(0, BADGES_SHOWN),
      };
    });
    const self = computed(() => refOf("entry", props.entry.id));
    const pending = computed(() => props.entry.pending && !readonly.value);
    const moves = computed(() => props.kind.look === "era" && !readonly.value && { up: props.index > 0, down: props.index < book.value.entriesOf(props.kind.id).length - 1 });
    // 挪了以后卡换了地方，焦点跟着它：用键盘的人能接着按
    const mover = ref(null);
    async function move(d) {
      await attempt(self.value, () => actions.moveEntry(props.entry.id, d));
      await nextTick();
      const [up, down] = mover.value?.children || [];
      const next = d < 0 ? [up, down] : [down, up];
      next.find((x) => x && !x.disabled)?.focus();
    }
    return { view, self, pending, moves, mover, move, busyRef, opened, LIST, COMMON, PAGE, SHEET };
  },
  template: `
    <div class="wp-card" :class="{ 'wp-pend': pending, 'wp-out': opened && opened.ref === self }" :data-card="self">
      <button type="button" class="wp-cb" :title="LIST.openTip" @click="$emit('open', $event)">
        <span v-if="entry.when" class="wp-when">{{ entry.when }}</span>
        <span class="wp-ctop"><span>{{ view.kick }}</span><span class="wp-ord">{{ view.order }}</span></span>
        <span class="wp-gl" aria-hidden="true">{{ entry.name[0] }}</span>
        <span class="wp-cname" :title="entry.name">{{ entry.name }}</span>
        <span class="wp-one">{{ view.one }}</span>
        <span class="wp-rules"><span v-for="r in view.rules" :key="r.id" class="wp-rule"><span>{{ r.text }}</span></span></span>
        <span v-if="view.extra" class="wp-ex" :title="view.extra">{{ view.extra }}</span>
        <span class="wp-ft"><span v-for="b in view.badges" :key="b.cls" :class="b.cls" :title="b.tip || null">{{ b.text }}</span></span>
      </button>
      <div v-if="moves" ref="mover" class="wp-moves">
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="!moves.up || busyRef" :aria-label="LIST.earlier(entry.name)" @click="move(-1)">{{ SHEET.up }}</button>
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="!moves.down || busyRef" :aria-label="LIST.later(entry.name)" @click="move(1)">{{ SHEET.down }}</button></div>
      <SmallDecide v-if="pending" class="wp-acts" :target="self" :revised="entry.revised"><span class="wp-byai" :title="entry.revised ? PAGE.aiRevised : null">{{ entry.revised ? PAGE.aiRevised : COMMON.aiWrote }}</span></SmallDecide>
    </div>`,
};
