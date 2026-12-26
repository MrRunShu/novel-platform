import { shallowReactive, watch } from "vue";
import { api } from "../api.js";
import { resource } from "../book/resource.js";
import { say } from "./notice.js";
import { reasonOf } from "../ui/index.js";

// 设置：全软件一份。每个动作后端都回改完以后的整份，直接换上。
export const settings = resource(() => api("GET", "/settings"));
// busy 正在等哪一家的哪个动作；outcome 是它的结果，形状见 settings/ProviderPane.js。refreshing 是正在后台问模型清单的那几家
export const doing = shallowReactive({ busy: null, outcome: null, refreshing: [] });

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
// 后台做、做好了补上；没做成就接着用手上的，不打扰人
async function quietly(path) {
  const before = settings.data;
  const now = await api("POST", "/settings" + path).catch(() => null);
  if (!now) return;
  if (settings.data === before) settings.data = now;
  else await settings.load(); // 等的时候他改过设置，这一份可能是改之前的
}
// 设置先给存下来的；还没查过的模型资料要加载各家的库，读完设置再去查
watch(() => settings.data, (now) => now?.providers.some((p) => p.models.some((m) => m.unchecked)) && quietly("/look-up"));

async function refresh(provider) {
  doing.refreshing = [...doing.refreshing, provider];
  await quietly(`/providers/${provider}/models/refresh`);
  doing.refreshing = doing.refreshing.filter((p) => p !== provider);
}

export const settingsEvents = {
  refresh,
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
