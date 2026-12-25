import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { refOf } from "../ui/index.js";
import ChangeMark from "./ChangeMark.js";
import { useWorld } from "./context.js";
import { PAGE, PERSON } from "./labels.js";
import RefChip from "./RefChip.js";
import RefText from "./RefText.js";

const OTHERS_SHOWN = 2;

// 人物卡左边的名片：名字、一句话、归属、性格、办事方式。rich：内容多的版，名字在卡头，其他归属先收着。
export default {
  components: { ChangeMark, RefChip, RefText },
  props: { person: { type: Object, required: true }, rich: Boolean },
  setup(props) {
    const { book } = useWorld();
    const all = ref(false);
    const hasHome = computed(() => !!book.value.entryOf(props.person.main_affiliation));
    const others = computed(() => props.person.other_affiliations);
    const shown = computed(() => (props.rich && !all.value ? others.value.slice(0, OTHERS_SHOWN) : others.value));
    return { all, book, hasHome, others, shown, refOf, OTHERS_SHOWN, PAGE, PERSON, COMMON };
  },
  template: `
    <div class="wp-face" :class="{ 'wp-rface': rich }" :data-scroll="rich ? '' : null">
      <div v-if="!rich" class="wp-pn">{{ person.name }}</div>
      <div class="wp-po"><RefText :text="person.one" /></div>
      <div class="wp-subh">{{ PERSON.affiliations }}<ChangeMark v-if="person.affiliation_changes" track="affiliation" :changes="person.affiliation_changes" /></div>
      <div class="wp-affs">
        <div class="wp-aff"><RefChip v-if="hasHome" :ref-id="refOf('entry', person.main_affiliation)" /><RefChip v-else still :head="book.factions.name" :name="PAGE.free" />
          <span>{{ hasHome ? PERSON.home : PERSON.noHome }}</span></div>
        <div v-for="id in shown" :key="id" class="wp-aff"><RefChip :ref-id="refOf('entry', id)" /><span>{{ PERSON.other }}</span></div>
        <button v-if="rich && others.length > OTHERS_SHOWN" type="button" class="ui-lk ui-lk--s ui-lk--gray wp-more" @click="all = !all">{{ all ? COMMON.fold : PERSON.moreAffiliations(others.length - OTHERS_SHOWN) + ' ▸' }}</button>
      </div>
      <template v-if="person.tags.length || person.way">
        <div class="wp-subh">{{ PERSON.character }}</div>
        <div v-if="person.tags.length" class="wp-tags"><span v-for="t in person.tags" :key="t" class="wp-tag">{{ t }}</span></div>
        <div v-if="person.way" class="wp-way"><RefText :text="person.way" /></div></template>
      <span v-if="!rich" class="wp-wm2" aria-hidden="true" :data-mark="person.name[0]"></span>
    </div>`,
};
