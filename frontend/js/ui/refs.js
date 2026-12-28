// 引用：每样东西写成「种类:id」，去哪里、指谁都用它。
// 种类：card volume stage step chapter line seed entry person system kind template blend requirement（「我的要求」里的一条），一张故事卡的待处理是 inbox，正文页打开一章是 read，一页是 page（page:world）。
export const refOf = (kind, id) => `${kind}:${id}`;
export const refType = (ref) => ref.slice(0, ref.indexOf(":"));
export const refId = (ref) => ref.slice(ref.indexOf(":") + 1);
