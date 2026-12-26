import { computed } from "vue";
import { lineActions } from "../book/lineActions.js";
import { use } from "../book/resource.js";
import { toLinesPage } from "../book/shapes.js";
import LinesPage from "../linespage/LinesPage.js";
import { useBook } from "./bookContext.js";

export default {
  components: { LinesPage },
  setup() {
    const { book, goTo, lineView, title, nameOf, closable, closePage } = useBook();
    const source = use(() => book.lines);
    const page = computed(() => source.value.data && toLinesPage(source.value.data, nameOf));
    const view = computed({ get: () => lineView.value.view, set: (now) => (lineView.value = { ...lineView.value, view: now }) });
    return { source, page, view, lineView, title, goTo, perform: lineActions(book), closable, closePage };
  },
  template: `
    <LinesPage v-model:view="view" v-bind="page || {}" :book-name="title" :loading="!page" :error="page ? '' : source.error" :flash-id="lineView.flashId" :query="lineView.query" :closable="closable" :perform="perform"
               @go="goTo" @close="closePage" @retry="source.load" />`,
};
