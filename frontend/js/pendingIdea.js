// 总览页点台词 → 世界观页补完的第一张问题卡带入这句话。只放在内存里：刷新页面自然丢掉，取一次就清空，
// 所以不会在之后别的进入方式里重复出现。
let pending = null; // {novelId, text}

export function setPendingIdea(novelId, text) {
  pending = { novelId, text };
}

export function takePendingIdea(novelId) {
  const mine = pending?.novelId === novelId ? pending.text : "";
  pending = null;
  return mine;
}
