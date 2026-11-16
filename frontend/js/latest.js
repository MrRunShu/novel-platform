// 慢的旧请求不能盖掉新的（换书、换卡、连续刷新）：
//   const begin = latestOnly();  async function load() { const isLatest = begin(); const data = await …; if (!isLatest()) return; … }
export function latestOnly() {
  let seq = 0;
  return () => {
    const mine = ++seq;
    return () => mine === seq;
  };
}
