// 书脊方块的颜色和上面那个字。画布只给了四种示例色：有名字的按 id 固定轮前三种，没起名的用最后一种。
const COVERS = ["#CFE0D4", "#E6DFCF", "#E3DAD3"];
const UNNAMED_COVER = "#E9E7E0";

export function bookCover(book) {
  if (book.cover) return book.cover;
  if (!book.name) return UNNAMED_COVER;
  let sum = 0;
  for (const ch of String(book.id)) sum += ch.charCodeAt(0);
  return COVERS[sum % COVERS.length];
}

export const bookInitial = (book) => (book.name ? [...book.name][0] : "");
