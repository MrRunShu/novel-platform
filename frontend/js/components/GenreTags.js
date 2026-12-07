import { computed, onMounted, ref, watch } from "vue";
import { api, errorText } from "../api.js";
import { LABELS } from "../labels.js";
import { novels } from "../stores/novel.js";

const L = LABELS.genres;
const MAX_GENRES = 3; // 和后端 novels.set_genres 一致

// 名单整个页面共用一份，取一次
let whitelist = null;
const loadWhitelist = () => (whitelist ??= api("GET", "/genres").catch((e) => ((whitelist = null), Promise.reject(e))));

// 这本书的题材标签（世界观页"大纲"纲块顶上的一行）：每个带 ×，末尾"＋ 加题材"从名单里挑，最多 3 个。
// AI 开书时会改题材，作者在这里改。大纲被改写（version）或书列表里这本书的题材变了就重新取。
export default {
  props: { novelId: { type: String, required: true }, version: { type: String, default: "" } },
  setup(props) {
    const genres = ref([]);
    const names = ref([]);
    const menuOpen = ref(false);
    const error = ref("");
    const path = () => `/novels/${encodeURIComponent(props.novelId)}`;

    async function load() {
      try {
        genres.value = (await api("GET", path())).genres ?? [];
      } catch (e) {
        error.value = errorText(e);
      }
    }
    onMounted(load);
    const listed = () => String(novels.list.find((b) => b.novel_id === props.novelId)?.genres ?? "");
    watch([() => props.novelId, () => props.version, listed], load);

    const menu = computed(() => names.value.filter((n) => !genres.value.includes(n)));
    const canAdd = computed(() => genres.value.length < MAX_GENRES);

    async function save(list) {
      error.value = "";
      try {
        genres.value = (await api("PUT", `${path()}/genres`, { genres: list })).genres;
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const remove = (name) => save(genres.value.filter((n) => n !== name));
    const add = (name) => {
      menuOpen.value = false;
      return save([...genres.value, name]);
    };
    async function toggleMenu() {
      menuOpen.value = !menuOpen.value;
      if (menuOpen.value && !names.value.length) {
        try {
          names.value = await loadWhitelist();
        } catch (e) {
          menuOpen.value = false;
          error.value = errorText(e);
        }
      }
    }
    return { L, genres, menu, menuOpen, canAdd, error, remove, add, toggleMenu };
  },
  template: `
    <div class="genres" @keydown.esc="menuOpen = false">
      <div class="pl-line genres__row">
        <span class="genres__label">{{ L.label }}</span>
        <span v-for="g in genres" :key="g" class="pl-chip scn">{{ g }}<button type="button" class="pl-chip__x" :aria-label="L.remove(g)" @click="remove(g)">×</button></span>
        <span v-if="!genres.length" class="genres__none">{{ L.none }}</span>
        <button v-if="canAdd" type="button" class="pl-addscn" :aria-expanded="menuOpen" @click="toggleMenu">{{ L.add }}</button>
      </div>
      <div v-if="menuOpen" class="pl-menu" role="group" :aria-label="L.menu">
        <button v-for="n in menu" :key="n" type="button" @click="add(n)">{{ n }}</button>
      </div>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </div>`,
};
