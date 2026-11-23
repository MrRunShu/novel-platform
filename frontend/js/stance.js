// 人物的立场：状态里名叫"立场"的那一项，值取这三个之一时派系里的人物行上色（友方绿、中立土黄、敌对砖红）；其他写法照字显示、不上色。
export const STANCES = ["友方", "中立", "敌对"];
const KIND = { 友方: "friend", 中立: "neutral", 敌对: "foe" };
export const stanceKind = (value) => KIND[value] ?? "";
