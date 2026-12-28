// 一行字大约多宽。排布都是先算好再画，不去量页面
export const textWidth = (text, size) => Array.from(text).reduce((n, c) => n + (c.charCodeAt(0) > 255 ? size : size * 0.56), 0);
