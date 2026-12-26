import { computed } from "vue";
import { useRoute } from "vue-router";
import { use } from "../book/resource.js";
import { toVolume } from "../book/cardShapes.js";
import { toLine } from "../book/shapes.js";
import { renameCard } from "../book/story.js";
import { dropDrafts } from "../ui/index.js";
import VolumePage from "../volumepage/VolumePage.js";
import { useBook } from "./bookContext.js";
import { DESK } from "./labels.js";

export default {
  components: { VolumePage },
  setup() {
    const route = useRoute();
    const { book, desk, goTo, title, nameOf, flashId, openForm, removeNode, typing, closable, closePage } = useBook();
    const id = computed(() => route.params.volume);
    const source = use(() => id.value && book.volume(id.value));
    const volume = computed(() => source.value?.data && toVolume(source.value.data, toLine, nameOf));
    // 往前、往后挪一格：挪到那一张的前面；往后挪是挪到再后一张的前面，没有就排最后
    function moveCard(cardId, d) {
      const { cards } = volume.value;
      const at = cards.findIndex((c) => c.id === cardId);
      const before = cards[d < 0 ? at - 1 : at + 2];
      return book.change("POST", "/shelf/move", { id: cardId, volume_id: id.value, before_id: before?.id || null });
    }
    const actions = {
      saveVolume: (cells) => book.change("PUT", `/volumes/${id.value}`, cells),
      renameCard: (cardId, name) => renameCard(book, cardId, name),
      moveCard,
      // 页面上的确认框已经说清会丢什么
      async demote() {
        const volumeId = id.value;
        const [card] = volume.value.cards;
        await book.change("POST", `/volumes/${volumeId}/demote`, { confirm: true }, { done: () => goTo(`card:${card.id}`) });
        dropDrafts(`volume:${volumeId}`);
      },
    };
    const quote = () => desk.quote(`volume:${id.value}`, DESK.outline, volume.value.premise.text);
    const add = () => openForm("card", { volumeId: id.value });
    const draft = computed(() => (typing.value?.volumeId === id.value ? typing.value.text : null));
    return { source, volume, title, flashId, actions, quote, add, addVolume: () => openForm("volume"), removeNode, draft, goTo, closable, closePage };
  },
  template: `
    <VolumePage :volume="volume" :error="volume ? '' : source?.error || ''" :book="title" :actions="actions" :draft="draft" :fresh-id="flashId" :closable="closable"
                @go="goTo" @close="closePage" @retry="source.load" @quote="quote" @add-card="add" @add-volume="addVolume" @remove-card="removeNode" />`,
};
