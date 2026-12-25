import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import Icon from "./Icon.js";
import LeaveDialog from "./LeaveDialog.js";
import { chat } from "../stores/chat.js";
import { worldRoute } from "../nodes.js";
import { readStored, writeStored } from "../storage.js";
import { novels, loadNovels, createBlankNovel, newBook, bookTitle, isUntitled } from "../stores/novel.js";

const STORAGE_KEY = "novel-platform.nav-open";

export default {
  components: { Icon, LeaveDialog },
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

    // 失败时回书架：错误提示在"新建一本"卡里
    async function startNew() {
      const id = await createBlankNovel();
      await router.push(id ? worldRoute(id) : "/");
    }

    const items = computed(() => novels.list.map((b) => ({ id: b.novel_id, name: bookTitle(b, novels.list), untitled: isUntitled(b) })));

    return { open, toggle, items, newBook, atShelf, bookHref, route, startNew, chat };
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

        <a class="nav__item" href="#/settings" title="设置" :aria-current="route.path === '/settings' ? 'page' : 'false'">
          <Icon name="gear" :size="22" :stroke="1.8" />
          <span v-if="open" class="nav__label">设置</span>
        </a>

        <template v-if="open">
          <div class="nav__divider"></div>
          <span class="nav__head">我的小说</span>
          <a v-for="b in items" :key="b.id" class="nav__item" :href="bookHref(b.id)" :title="b.name"
             :aria-current="route.params.id === b.id ? 'page' : 'false'">
            <Icon name="book" :size="22" :stroke="1.8" />
            <span class="nav__label" :class="{ untitled: b.untitled }">{{ b.name }}</span>
          </a>
          <a class="nav__item" href="#/" title="新建小说" :aria-disabled="newBook.busy" @click.prevent="startNew">
            <Icon name="plus" :size="22" :stroke="1.8" />
            <span class="nav__label">新建小说</span>
          </a>
        </template>
      </nav>
      <main class="shell__main" :class="{ 'shell__main--bare': route.meta.bare }">
        <router-view :key="chat.pageTick" />
      </main>
      <LeaveDialog />
    </div>`,
};
