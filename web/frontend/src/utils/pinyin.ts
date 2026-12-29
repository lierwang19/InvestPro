import { ref } from 'vue'

type PinyinFn = (text: string, options?: { pattern?: 'first'; toneType?: 'none' }) => string

let pinyinFn: PinyinFn | null = null
let loadPromise: Promise<PinyinFn | null> | null = null
const initialsCache = new Map<string, string>()

/** 响应式标记：pinyin-pro 异步加载完成后触发依赖它的 computed 自动重算 */
export const pinyinLoaded = ref(false)

export function ensurePinyinLoaded(): Promise<PinyinFn | null> {
  if (pinyinFn) return Promise.resolve(pinyinFn)
  if (!loadPromise) {
    loadPromise = import('pinyin-pro')
      .then((mod) => {
        pinyinFn = mod.pinyin as PinyinFn
        initialsCache.clear()
        pinyinLoaded.value = true
        return pinyinFn
      })
      .catch(() => null)
  }
  return loadPromise
}

/**
 * 同步返回拼音首字母（带内存缓存）。
 * 首次调用若 pinyin-pro 尚未加载，会自动触发异步按需加载；加载完成后 pinyinLoaded.value 变为 true，
 * 在 Vue computed 中读取 pinyinLoaded.value 即可自动刷新搜索结果。
 */
export function toPinyinInitials(text: string): string {
  if (!text) return ''
  // 读取响应式标记，使 computed 在异步加载完成后自动重算
  void pinyinLoaded.value
  if (!pinyinFn) {
    void ensurePinyinLoaded()
    return ''
  }
  const cached = initialsCache.get(text)
  if (cached !== undefined) return cached
  try {
    const val = pinyinFn(text, { pattern: 'first', toneType: 'none' }).replace(/\s/g, '').toLowerCase()
    if (initialsCache.size > 4000) initialsCache.clear()
    initialsCache.set(text, val)
    return val
  } catch {
    return ''
  }
}
