import { createApp } from "vue";
import { router } from "./router.js";
import { trackOpened } from "./stores/novel.js";
import AppShell from "./components/AppShell.js";
import { installUiScale } from "./uiScale.js";

installUiScale();
trackOpened(router);
createApp(AppShell).use(router).mount("#app");
