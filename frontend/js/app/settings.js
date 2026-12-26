import { shallowReactive } from "vue";
import { api } from "../api.js";
import { resource } from "../book/resource.js";
import { say } from "./notice.js";
import { reasonOf } from "../ui/index.js";

// 设置：全软件一份。每个动作后端都回改完以后的整份，直接换上。
export const settings = resource(() => api("GET", "/settings"));
// busy 正在等哪一家的哪个动作；outcome 是它的结果，形状见 settings/ProviderPane.js
export const doing = shallowReactive({ busy: null, outcome: null });

const put = (path, body) => api("PUT", "/settings" + path, body);
const drop = (path) => api("DELETE", "/settings" + path);

async function atProvider(where, provider, work) {
  doing.busy = { where, provider };
  try {
    settings.data = await work;
    doing.outcome = { where, provider, ok: true, text: "" };
  } catch (e) {
    doing.outcome = { where, provider, ok: false, text: reasonOf(e) };
  } finally {
    doing.busy = null;
  }
}
// 选一下就存的那几样：没存上就在底下说一句，画面还是原来选的
async function choose(work) {
  try {
    settings.data = await work;
  } catch (e) {
    say(reasonOf(e));
    settings.data = { ...settings.data };
  }
}

export const settingsEvents = {
  connect: ({ provider, key, base_url }) => atProvider("connect", provider, put(`/providers/${provider}`, { key: key || null, base_url })),
  disconnect: (provider) => atProvider("connect", provider, drop(`/providers/${provider}`)),
  "add-model": ({ provider, name, context }) => atProvider("model", provider, put(`/providers/${provider}/models`, { name, context })),
  "remove-model": ({ provider, name }) => atProvider("model", provider, drop(`/providers/${provider}/models?name=${encodeURIComponent(name)}`)),
  favorite: ({ provider, name, on }) => choose(put(`/providers/${provider}/favorites`, { name, on })),
  default: (choice) => choose(put("/default", choice)),
  assign: ({ task, ...choice }) => choose(put(`/tasks/${task}`, choice)),
  compact: (value) => choose(put("/compact-at", { value })),
};

export const defaultModel = () => settings.data?.default.using?.model || "";
