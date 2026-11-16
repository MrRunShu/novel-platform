import { computed, nextTick, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import Icon from "./Icon.js";
import { readStored, writeStored } from "../storage.js";
import { novels, loadNovels } from "../stores/novel.js";

const STORAGE_KEY = "novel-platform.nav-open";

export default {
  components: { Icon },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const open = ref(readStored(STORAGE_KEY) !== "0");
    onMounted(loadNovels);

    const toggle = () => {
      open.value = !open.value;
      writeStored(STORAGE_KEY, open.value ? "1" : "0");
    };
    const atShelf = computed(() => route.path === "/");
    const bookHref = (id) => `#/n/${encodeURIComponent(id)}`;

    // 新建在书架页的"新建一本"卡里做：先回书架，再把焦点给书名框
    async function startNew() {
      await router.push("/");
      await nextTick();
      const input = document.getElementById("new-title");
      input?.scrollIntoView({ block: "center" });
      input?.focus();
    }

    return { open, toggle, novels, atShelf, bookHref, route, startNew };
  },
  template: `
    <div class="shell">
      <nav class="nav" :class="{ 'nav--collapsed': !open }" aria-label="全局导航">
        <div class="nav__top">
          <button type="button" class="nav__toggle" aria-label="收起或展开侧边栏" :aria-expanded="open" @click="toggle">
            <Icon name="menu" />
          </button>
          <a v-if="open" class="nav__brand" href="#/">网文平台</a>
        </div>

        <a class="nav__item" href="#/" :title="open ? '书架（回到首页）' : '书架'" :aria-current="atShelf ? 'page' : 'false'">
          <Icon name="home" :size="22" :stroke="1.8" />
          <span v-if="open" class="nav__label">书架（回到首页）</span>
        </a>

        <template v-if="open">
          <div class="nav__divider"></div>
          <span class="nav__head">我的小说</span>
          <a v-for="b in novels.list" :key="b.novel_id" class="nav__item" :href="bookHref(b.novel_id)" :title="b.title"
             :aria-current="route.params.id === b.novel_id ? 'page' : 'false'">
            <Icon name="book" :size="22" :stroke="1.8" />
            <span class="nav__label">{{ b.title }}</span>
          </a>
          <a class="nav__item" href="#/" title="新建小说" @click.prevent="startNew">
            <Icon name="plus" :size="22" :stroke="1.8" />
            <span class="nav__label">新建小说</span>
          </a>
        </template>
      </nav>
      <main class="shell__main" :class="{ 'shell__main--bare': route.meta.bare }">
        <router-view />
      </main>
    </div>`,
};
