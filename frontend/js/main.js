import { createApp } from "vue";
import { router } from "./router.js";
import { trackBook } from "./stores/chat.js";
import { trackOpened } from "./stores/novel.js";
import AppShell from "./components/AppShell.js";
import { installUiScale } from "./uiScale.js";

installUiScale();
trackOpened(router);
trackBook(router);
createApp(AppShell).use(router).mount("#app");
