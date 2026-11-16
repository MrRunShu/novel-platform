// localStorage 在隐私模式、被禁用时会抛错：读不到就当没记过，写不进去也不影响使用。
export function readStored(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeStored(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* 记不住也不影响使用 */
  }
}
