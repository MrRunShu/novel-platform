import { computed, onMounted, ref } from "vue";
import { FormActs, useForm } from "../ui/index.js";
import { OWN } from "../worldtemplates/labels.js";
import { isEscape, useWorld } from "./context.js";
import Fields from "./Fields.js";
import { BLUEPRINT, PAGE, SAVE } from "./labels.js";
import { draftKey, draftProblem, trimDraft } from "./newForms.js";

export const SAVE_KEY = draftKey("template");

// 把这本书现在的世界另存为模板。总会放进「我的模板」，还能另外放进几个大类。存好了发 saved（它的 id 和名字）。
export default {
  components: { Fields, FormActs },
  props: { shelf: { type: Object, required: true } },
  emits: ["saved", "cancel"],
  setup(props, { emit }) {
    const { book, actions } = useWorld();
    const root = ref(null);
    const { draft, form, save, cancel } = useForm(() => SAVE_KEY, () => ({ name: "", one: "", groups: [] }), emit);
    const taken = (d) => props.shelf.all.some((t) => t.name === d.name.trim()) && PAGE.duplicate;
    const fields = [
      { key: "name", type: "text", span: 2, required: true, block: true, warn: taken, ...SAVE.name },
      { key: "one", type: "text", span: 4, ...SAVE.one },
    ];
    const groups = computed(() => props.shelf.library.groups.filter((g) => g.id !== OWN));
    const toggle = (id) => (form.value.groups = form.value.groups.includes(id) ? form.value.groups.filter((x) => x !== id) : [...form.value.groups, id]);
    const what = computed(() => SAVE.what(book.value.world.entries.filter((e) => !e.spare).length, book.value.world.systems.length));
    const problem = computed(() => draftProblem(fields, form.value));
    async function submit() {
      const body = trimDraft(form.value);
      const made = !problem.value && (await save(() => actions.saveTemplate(body)));
      if (made) emit("saved", made.id, body.name);
    }
    onMounted(() => {
      root.value.scrollIntoView({ block: "nearest" });
      root.value.querySelector("input").focus({ preventScroll: true });
    });
    return { root, draft, form, fields, groups, toggle, what, problem, submit, cancel, isEscape, BLUEPRINT, SAVE };
  },
  template: `
    <div ref="root" class="wp-new" role="group" :aria-label="BLUEPRINT.saveAs" @keydown="isEscape($event) && !draft.busy && cancel()">
      <div class="wp-newh"><span class="wp-t">{{ BLUEPRINT.saveAs }}</span><span class="wp-w" :title="what">{{ what }}</span></div>
      <Fields :fields="fields" :now="form" :busy="draft.busy" @enter="submit" />
      <div v-if="groups.length" class="fm-f"><span class="fm-lb">{{ SAVE.groups.label }}<span class="fm-lb__opt">{{ SAVE.groups.hint }}</span></span>
        <div class="wt-chips" role="group" :aria-label="SAVE.groups.label"><button v-for="g in groups" :key="g.id" type="button" class="wt-chip" :class="{ 'wt-on': form.groups.includes(g.id) }"
          :aria-pressed="form.groups.includes(g.id)" :title="g.name" :disabled="draft.busy" @click="toggle(g.id)"><span class="ui-one">{{ g.name }}</span></button></div></div>
      <FormActs :submit="SAVE.submit" :busy="draft.busy" :error="draft.error" :need="problem" @submit="submit" @cancel="cancel" />
    </div>`,
};
