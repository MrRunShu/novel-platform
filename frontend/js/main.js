import { createApp } from "vue";
import App from "./app/App.js";
import { router } from "./app/router.js";
import { installUiScale } from "./uiScale.js";

installUiScale();
createApp(App).use(router).mount("#app");
