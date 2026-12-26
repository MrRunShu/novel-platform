import { computed } from "vue";
import { Glyph, peekDraft, refOf } from "../ui/index.js";
import { useWorld } from "./context.js";
import DraftForm from "./DraftForm.js";
import { FACTION, LIST, PAGE, TIERS } from "./labels.js";
import { FREE } from "./newForms.js";
import PersonCard from "./PersonCard.js";
import SmallDecide from "./SmallDecide.js";

const RULES_SHOWN = 2;
const FACES_SHOWN = 6;

// 势力与种族：一个派系一个匣，人物卡立在匣里，最后永远是「未分配」。能同时开几个。
export default {
  components: { DraftForm, Glyph, PersonCard, SmallDecide },
  props: {
    opened: { type: Object, required: true }, // Set：打开着的匣（派系 id 或 FREE）
    form: { type: Object, default: null }, // 正在新建：派系的放在「未分配」前面，人物的放在他那个派系里
    home: { type: [String, Number], default: "" }, // 新建人物时在哪一匣里点的
    saveForm: { type: Function, required: true },
  },
  emits: ["toggle", "open", "add-person", "cancel"],
  setup(props) {
    const { book, readonly, openRef } = useWorld();
    const draftName = computed(() => (props.form && peekDraft(props.form.keep)?.fields.name) || FACTION.newPerson);
    const boxes = computed(() => {
      const b = book.value;
      const rows = b.entriesOf(b.factions.id).map((entry) => box(b, entry));
      return readonly.value ? rows : [...rows, box(b, null)]; // 模板不带人物，没有「未分配」
    });
    function box(b, entry) {
      const members = b.membersOf(entry?.id);
      const count = TIERS.map((t) => [t.label, members.own.filter((p) => p.tier === t.value).length]).filter(([, n]) => n);
      return {
        key: entry ? entry.id : FREE,
        entry,
        name: entry ? entry.name : PAGE.free,
        one: entry ? b.plain(entry.one) : FACTION.freeNote,
        tags: (entry?.tags || []).map((t) => b.parts(t)).map((parts) => ({ text: parts.filter((p) => !p.ref).map((p) => p.text).join("").trim(), ref: parts.find((p) => p.ref) || null })),
        rules: (entry?.rules || []).filter((r) => !r.pending).slice(0, RULES_SHOWN),
        relations: (entry?.relations || []).map((r) => b.nameOf(r, PAGE.gone)),
        members,
        faces: members.all.slice(0, FACES_SHOWN),
        sum: readonly.value ? FACTION.noPeopleInTemplate : [count.length ? count.map(([l, n]) => `${l} ${n}`).join(" · ") : members.own.length ? PAGE.people(members.own.length) : FACTION.noOwn, members.guest.length ? FACTION.guests(members.guest.length) : ""].filter(Boolean).join(" · "),
        pending: !!entry?.pending && !readonly.value,
        adding: props.form?.type === "person" && String(props.home) === String(entry ? entry.id : FREE),
      };
    }
    return { boxes, book, readonly, openRef, draftName, refOf, FREE, FACTION, LIST, PAGE };
  },
  template: `
    <template v-for="r in boxes" :key="r.key">
      <DraftForm v-if="r.key === FREE && form && form.type === 'faction'" :spec="form" :save="saveForm" @cancel="$emit('cancel')" />
      <section class="wp-fac" :class="{ 'wp-opened': opened.has(r.key), 'wp-free': !r.entry, 'wp-pend': r.pending }" :data-card="r.entry ? refOf('entry', r.entry.id) : FREE">
        <div class="wp-fach" @click="$emit('toggle', r.key)">
          <span class="wp-crest" aria-hidden="true">{{ r.entry ? r.name[0] : '' }}</span>
          <span class="wp-facmid">
            <span class="wp-facn"><button type="button" class="wp-facbtn ui-one" :title="r.name" :aria-expanded="opened.has(r.key)" @click.stop="$emit('toggle', r.key)">{{ r.name }}</button>
              <span v-if="r.pending" class="wp-byai">{{ r.entry.revised ? PAGE.aiRevised : PAGE.aiPending }}</span>
              <template v-for="(t, i) in r.tags" :key="i">
                <button v-if="t.ref" type="button" class="wp-ftag wp-rel" :disabled="t.ref.gone" @click.stop="openRef(t.ref.ref, $event)"><i>{{ t.text }}</i><b>{{ t.ref.name }}</b></button>
                <span v-else class="wp-ftag"><i>{{ t.text }}</i></span></template></span>
            <span class="wp-faco" :title="r.one">{{ r.one }}</span></span>
          <span class="wp-minis" aria-hidden="true"><template v-if="!opened.has(r.key)"><i v-for="p in r.faces" :key="p.id" :class="p.pending ? 'wp-yl' : 'wp-' + p.tier">{{ p.name[0] }}</i></template></span>
          <span class="ui-pm">{{ PAGE.people(r.members.all.length) }}</span><span class="wp-chv" :class="{ 'wp-up': opened.has(r.key) }"><Glyph name="down" :size="14" /></span>
          <SmallDecide v-if="r.pending" class="wp-facacts" :target="refOf('entry', r.entry.id)" :revised="r.entry.revised" @click.stop />
        </div>
        <template v-if="opened.has(r.key)">
          <div v-if="r.entry" class="wp-facb">
            <div v-for="t in r.rules" :key="t.id" class="wp-bl"><span>{{ book.plain(t.text) }}</span></div>
            <div class="wp-facmore"><button type="button" class="ui-lk" :title="FACTION.openTip" @click="$emit('open', refOf('entry', r.entry.id), $event)">{{ FACTION.open }}</button>
              <span v-if="r.relations.length" class="ui-pm ui-one">{{ LIST.relations(r.relations) }}</span></div></div>
          <div class="wp-mem">
            <div class="wp-memh"><b>{{ FACTION.members }}</b><span>{{ r.sum }}</span></div>
            <div class="wp-pg">
              <PersonCard v-for="p in r.members.own" :key="p.id" :person="p" :place="String(r.key)" @open="$emit('open', refOf('person', p.id), $event, r.key)" />
              <PersonCard v-for="p in r.members.guest" :key="'g' + p.id" :person="p" guest :place="String(r.key)" @open="$emit('open', refOf('person', p.id), $event, r.key)" />
              <div v-if="r.adding" class="wp-addp wp-addp--draft"><span class="ui-one">{{ draftName }}</span><span>{{ PAGE.notYet }}</span></div>
              <button v-else-if="!readonly" type="button" class="wp-addp" @click="$emit('add-person', r.key)">{{ LIST.addPerson }}</button></div>
            <DraftForm v-if="r.adding" :key="r.key" class="wp-pform" :spec="form" :save="saveForm" @cancel="$emit('cancel')" /></div>
        </template>
      </section>
    </template>`,
};
