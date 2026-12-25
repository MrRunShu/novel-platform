import { inject, provide } from "vue";

// 世界观页里各块共用的东西：按引用查名字、点引用去哪、弹「挑引用」小窗、发请求。
// 只在这个文件夹里用；外面只和 WorldPage 打交道。
const KEY = Symbol("worldpage");
export const provideWorld = (context) => provide(KEY, context);
export const useWorld = () => inject(KEY);

// 输入法选字时的回车、Esc 都是给输入法的
export const isEnter = (e) => e.key === "Enter" && !e.isComposing;
export const isEscape = (e) => e.key === "Escape" && !e.isComposing;
