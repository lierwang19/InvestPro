import {
  computed,
  onActivated,
  onDeactivated,
  onUnmounted,
  ref,
  watch,
  type ComputedRef,
  type Ref,
} from 'vue'

/**
 * Render a long table in animation-frame batches.
 * Lists no larger than initialCount are returned unchanged, so small fixtures stay synchronous.
 */
export function useProgressiveList<T>(
  source: Ref<T[]> | ComputedRef<T[]>,
  options?: { initialCount?: number; batchSize?: number },
): ComputedRef<T[]> {
  const initialCount = options?.initialCount ?? 45
  const batchSize = options?.batchSize ?? 45
  const visibleCount = ref(initialCount)
  let raf = 0
  let active = true

  const cancelScheduled = () => {
    if (raf) {
      cancelAnimationFrame(raf)
      raf = 0
    }
  }

  const scheduleNext = () => {
    if (!active) return
    if (raf || visibleCount.value >= source.value.length) return
    raf = requestAnimationFrame(() => {
      raf = 0
      if (!active) return
      const total = source.value.length
      if (visibleCount.value >= total) return
      visibleCount.value = Math.min(total, visibleCount.value + batchSize)
      scheduleNext()
    })
  }

  watch(
    () => source.value,
    (next, prev) => {
      const nextLen = next?.length ?? 0
      const prevLen = prev?.length ?? 0
      if (nextLen <= initialCount) {
        cancelScheduled()
        visibleCount.value = initialCount
        return
      }
      const shrunk = nextLen < prevLen
      const replacedFromEmpty = prevLen === 0 && nextLen > initialCount
      if (shrunk || replacedFromEmpty) {
        cancelScheduled()
        visibleCount.value = initialCount
      }
      scheduleNext()
    },
    { immediate: true },
  )

  onDeactivated(() => {
    active = false
    cancelScheduled()
  })
  onUnmounted(() => {
    active = false
    cancelScheduled()
  })
  onActivated(() => {
    active = true
    scheduleNext()
  })

  return computed(() => {
    const rows = source.value
    if (!rows || rows.length <= initialCount) return rows
    if (visibleCount.value >= rows.length) return rows
    return rows.slice(0, visibleCount.value)
  })
}
