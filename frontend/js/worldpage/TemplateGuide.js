import { computed } from "vue";
import { TEMPLATES } from "../worldtemplates/labels.js";
import { BLUEPRINT } from "./labels.js";

// 还没点开哪一份时，简介栏里放的指路：看着一个大类就写这几份有什么不同，看着全部就列各大类有哪些
export default {
  props: { shelf: { type: Object, required: true }, title: { type: String, required: true }, locked: Boolean },
  setup(props) {
    const view = computed(() => {
      const { group, groups } = props.shelf;
      if (!group) {
        const rows = groups.map((g) => ({ id: g.id, name: g.name, note: TEMPLATES.count(g.items.length), text: g.items.map((t) => t.name).join("、"), go: () => props.shelf.open(g.id) }));
        return { title: props.title, lead: props.locked ? BLUEPRINT.guideLocked : BLUEPRINT.guide, head: BLUEPRINT.byGroup, rows };
      }
      const rows = group.items.filter((t) => t.about.differs).map((t) => ({ id: t.id, name: t.name, text: t.about.differs, go: () => props.shelf.look(t.id) }));
      return { title: BLUEPRINT.groupTitle(group.name, group.items.length), lead: group.lead, head: BLUEPRINT.differ, rows };
    });
    return { view };
  },
  template: `
    <div class="wt-gt">{{ view.title }}</div><div class="wt-gl">{{ view.lead }}</div>
    <div v-if="view.rows.length" class="wt-gs"><div class="wt-gh">{{ view.head }}</div>
      <button v-for="r in view.rows" :key="r.id" type="button" class="wt-gr" @click="r.go"><span><b>{{ r.name }}</b><i v-if="r.note">{{ r.note }}</i></span><span>{{ r.text }}</span></button></div>`,
};
