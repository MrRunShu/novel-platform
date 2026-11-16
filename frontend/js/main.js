import { createApp } from "vue";
import { router } from "./router.js";
import { trackPosition } from "./position.js";
import AppShell from "./components/AppShell.js";

trackPosition(router);
createApp(AppShell).use(router).mount("#app");
