// 设置数据（GET /api/settings 的返回）里和「选模型」有关的几个纯函数。设置窗口和聊天输入框下面一栏共用。
import { TASKS } from "../labels/settings.js";

const SEP = "\u0000"; // 模型名里会有 /、:，用一个不会出现的字符把服务商和模型拼成一个值

export const modelKey = (provider, model) => (provider && model ? provider + SEP + model : "");
export const parseKey = (key) => {
  const [provider, model] = key.split(SEP);
  return { provider: provider || "", model: model || "" };
};

// 现在能用的服务商：连上了，而且要的包装了
export const usableProviders = (settings) => settings.providers.filter((p) => p.connected && !p.missing_package);

// 下拉里一家列哪几个：不超过 PER_PROVIDER 个，先保正在用的，再是收藏的、手动加的、内置的，还有空位才列清单上别的。先后不变
const PER_PROVIDER = 12;
function shortlist(provider, models) {
  const rank = (m) => [m.in_use, provider.favorites?.includes(m.name), m.own, m.built_in, true].findIndex(Boolean);
  const kept = new Set([...models].sort((a, b) => rank(a) - rank(b)).slice(0, PER_PROVIDER));
  return models.filter((m) => kept.has(m));
}

// 下拉里能选的模型：收藏的在前，其余按服务商的顺序。没列全，别的在「服务商」一页。
// current 是这个下拉现在选中的（modelKey 的值）：服务商已不提供的不列，除非正选着它
export function menuModels(settings, current) {
  const offered = (p) => p.models.filter((m) => !m.gone || modelKey(p.id, m.name) === current);
  const all = usableProviders(settings).flatMap((p) => shortlist(p, offered(p)).map((m) => ({ value: modelKey(p.id, m.name), provider: p.id, providerLabel: p.label, model: m.name, gone: !!m.gone, favorite: !!p.favorites?.includes(m.name) })));
  return all.sort((a, b) => b.favorite - a.favorite);
}

// 一项任务自己选的模型；两个都空是用默认模型。单子里没有的服务商（新版软件写的设置）不算选过，后端也这样看
export function ownModel(settings, task) {
  const { provider, model } = settings.tasks[task].chosen;
  return settings.providers.some((p) => p.id === provider) ? { provider, model } : { provider: "", model: "" };
}

// 一档强度叫什么、说明是什么；没选（空）时各家不一样
const tier = (provider, value) => (!value && TASKS.unset[provider]) || { name: TASKS.efforts[value], note: TASKS.effortNote[value] };

// 思考强度那一格：text 是上面写的（实际用的那一档），value 是选中的那一项，own 是单独设过；
// options 空着是不能选；follows 是没设时跟着默认模型的强度。不给 task 是问默认模型
export function effortOf(settings, task) {
  const { chosen, using } = task ? settings.tasks[task] : settings.default;
  const efforts = using?.efforts || [];
  const follows = !!task && !ownModel(settings, task).model;
  const own = efforts.includes(chosen.effort);
  if (!efforts.length) return { text: follows || !using?.efforts ? TASKS.noEffort : TASKS.effortUnsupported, value: "", own, follows, options: [] };
  const of = (value) => tier(using.provider, value);
  const unset = follows ? { label: TASKS.followDefault, note: of(settings.default.using?.effort || "").name } : { label: of("").name, note: of("").note };
  const options = [{ value: "", ...unset }, ...efforts.map((e) => ({ value: e, label: of(e).name, note: of(e).note }))];
  return { text: of(using.effort).name, value: own ? chosen.effort : "", own, follows, options };
}

// 搜索：空格隔开的几个词都要对上，不分大小写
export function searchModels(models, query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return models.filter((m) => words.every((w) => m.name.toLowerCase().includes(w)));
}

// 79000 → "79K"，1048576 → "1M"
export function shortTokens(n) {
  if (n >= 1_000_000) return Math.round(n / 100_000) / 10 + "M";
  if (n >= 1000) return Math.round(n / 1000) + "K";
  return String(n);
}

// 用了百分之几；不知道上限返回 null
export const usedPercent = (used, context) => (context ? Math.min(100, Math.round((used / context) * 100)) : null);

// 哪一档开始自动压缩（百分数）；"off" 是关了。没选过就用推荐值
export const compactPercent = (settings) => (settings.compact_at === "off" ? "off" : settings.compact_at || settings.tasks.chat.using?.recommended_percent || null);
