import { createApp } from "vue";
import { router } from "./router.js";
import { trackBook } from "./stores/chat.js";
import { trackOpened, trackPosition } from "./stores/novel.js";
import AppShell from "./components/AppShell.js";
import { installUiScale } from "./uiScale.js";

installUiScale();
trackOpened(router);
trackPosition(router);
trackBook(router);
createApp(AppShell).use(router).mount("#app");
