const store = new Map<string, unknown>();

export function getViewCache<T>(key: string): T | undefined {
  return store.get(key) as T | undefined;
}

export function setViewCache<T>(key: string, value: T): void {
  if (store.size > 128) store.clear();
  store.set(key, value);
}
