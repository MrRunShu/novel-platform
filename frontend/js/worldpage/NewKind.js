import { useWorld } from "./context.js";
import DraftForm from "./DraftForm.js";
import { NEW } from "./labels.js";
import { newForm } from "./newForms.js";

// 新建一个种类：占右边一整块。建好了发 made（它的 id）。
export default {
  components: { DraftForm },
  emits: ["made", "cancel"],
  setup(props, { emit }) {
    const { book, actions, flash } = useWorld();
    const spec = newForm("kind", { book: book.value });
    async function save(draft) {
      const { id } = await actions.createKind(spec.body(draft));
      flash("", draft.name);
      emit("made", id);
    }
    return { spec, save, NEW };
  },
  template: `
    <div class="wp-ph"><span class="wp-title">{{ NEW.kind.title }}</span><span class="ui-pm">{{ NEW.kind.heading }}</span></div>
    <div class="wp-about">{{ NEW.kind.lead }}</div>
    <div class="wp-lb" data-scroll><DraftForm :spec="spec" :save="save" @cancel="$emit('cancel')" /></div>`,
};
