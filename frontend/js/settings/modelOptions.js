// 设置数据（GET /api/settings 的返回）里和「选模型」有关的几个纯函数。设置窗口和聊天输入框下面一栏共用。

const SEP = "\u0000"; // 模型名里会有 /、:，用一个不会出现的字符把服务商和模型拼成一个值

export const modelKey = (provider, model) => (provider && model ? provider + SEP + model : "");
export const parseKey = (key) => {
  const [provider, model] = key.split(SEP);
  return { provider: provider || "", model: model || "" };
};

// 现在能用的服务商：连上了，而且要的包装了
export const usableProviders = (settings) => settings.providers.filter((p) => p.connected && !p.missing_package);

// 所有能选的模型：收藏的在前，其余按服务商的顺序
export function allModels(settings) {
  const all = usableProviders(settings).flatMap((p) => p.models.map((m) => ({ value: modelKey(p.id, m.name), provider: p.id, providerLabel: p.label, model: m.name, favorite: !!p.favorites?.includes(m.name) })));
  return all.sort((a, b) => b.favorite - a.favorite);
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
