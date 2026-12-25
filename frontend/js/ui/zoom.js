// 整页用 html{zoom} 缩放（js/uiScale.js）。鼠标坐标和 getBoundingClientRect 给的是缩放后的数，
// 排版用的 left／top／width 是缩放前的数。凡是拿鼠标位置去定位的地方都走这里换算，只写这一处。

// el 必须是普通的页面元素（有 offsetWidth），不能是 SVG 里的元素
export function scaleOf(el) {
  const box = el.getBoundingClientRect();
  return el.offsetWidth ? box.width / el.offsetWidth : 1;
}

// 鼠标在 el 里的位置，单位是 el 自己的排版像素
export function localPoint(el, event) {
  const box = el.getBoundingClientRect();
  const k = scaleOf(el);
  return { x: (event.clientX - box.left) / k, y: (event.clientY - box.top) / k };
}
