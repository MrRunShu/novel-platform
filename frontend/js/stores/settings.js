import { reactive } from "vue";
import { api, errorText } from "../api.js";

// 全软件一份的设置：data 是 GET /api/settings 的返回，没取到是 null。每次改动后端都返回最新的整份。
export const settings = reactive({ data: null, error: "" });

export async function loadSettings() {
  settings.error = "";
  try {
    settings.data = await api("GET", "/settings");
  } catch (e) {
    settings.error = errorText(e);
  }
}

// path 是 /settings 后面那一段；失败抛出，由点的地方显示
export async function changeSettings(method, path, body) {
  settings.data = await api(method, `/settings${path}`, body);
  return settings.data;
}

const ready = (p) => p.connected && !p.missing_package;

// 现在能选的模型：连上的服务商的每一个
export const usableModels = () =>
  (settings.data?.providers ?? []).filter(ready).flatMap((p) =>
    p.models.map((m) => ({ key: `${p.id} ${m.name}`, provider: p.id, model: m.name, label: `${p.label} · ${m.name}` })),
  );
