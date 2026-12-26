const RETRY = 1500; // 毫秒

// 听一条事件流，从 after 这个位置往后。on 是 { 事件名: (数据) => … }，另有 lost（断了）、back（又接上了）两样。
// 断线时浏览器自己带着最后的位置重连，不丢不重；它放弃了的（比如代理回了错误页），过一会儿从那个位置重开一条。
// 返回一个函数，调了就不听了。
export function listen(url, after, { lost, back, ...on }) {
  let source;
  let timer;
  let at = after;
  let broken = false;

  function open() {
    source = new EventSource(`${url}?after=${encodeURIComponent(at)}`);
    for (const [name, handle] of Object.entries(on)) {
      source.addEventListener(name, (e) => {
        at = e.lastEventId || at;
        handle(JSON.parse(e.data));
      });
    }
    source.onopen = () => {
      if (broken) back();
      broken = false;
    };
    source.onerror = () => {
      if (!broken) lost();
      broken = true;
      if (source.readyState === EventSource.CLOSED) timer = setTimeout(open, RETRY);
    };
  }
  open();
  return () => {
    clearTimeout(timer);
    source.close();
  };
}
