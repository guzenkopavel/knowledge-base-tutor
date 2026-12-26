import { useEffect, useRef, useState, type RefObject } from 'react'

// Visibility is a browser observation. Require the whole part to be in the
// viewport, painted and unobscured before reporting it to the host.
export function partIsVisible(element: HTMLElement): boolean {
  if (document.visibilityState !== 'visible' || !element.isConnected) return false
  const rect = element.getBoundingClientRect()
  // Browser scrolling rounds to device pixels. Allow the resulting
  // subpixel remainder while still testing painted hit points below.
  const pixel = 0.5
  if (!rect.width || !rect.height || rect.top < -pixel || rect.left < -pixel ||
      rect.bottom > window.innerHeight + pixel || rect.right > window.innerWidth + pixel) return false
  for (let node: HTMLElement | null = element; node; node = node.parentElement) {
    const style = getComputedStyle(node)
    if (style.visibility !== 'visible' || style.display === 'none' || Number(style.opacity) === 0) return false
  }
  const inset = Math.min(3, rect.width / 4, rect.height / 4)
  const points = [
    [rect.left + inset, rect.top + inset], [rect.right - inset, rect.top + inset],
    [rect.left + inset, rect.bottom - inset], [rect.right - inset, rect.bottom - inset],
    [rect.left + rect.width / 2, rect.top + rect.height / 2],
  ]
  return points.every(([x, y]) => {
    const hit = document.elementFromPoint(x, y)
    return !!hit && (hit === element || element.contains(hit))
  })
}

export function useVisibleParts(root: RefObject<HTMLElement | null>, revision: string,
  onVisible: (id: string) => Promise<boolean>) {
  const callback = useRef(onVisible)
  callback.current = onVisible
  const reported = useRef(new Set<string>())
  const pending = useRef(new Set<string>())
  const failed = useRef(new Set<string>())
  const seen = useRef(new Map<string, Set<string>>())
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const container = root.current
    if (!container || !('IntersectionObserver' in window) || !('ResizeObserver' in window) ||
        !('MutationObserver' in window) || typeof requestAnimationFrame !== 'function') return
    let frame = 0, secondFrame = 0
    const elements = [...container.querySelectorAll<HTMLElement>('[data-visible-part]')]
    const segments = new Map<string, Set<string>>()
    for (const el of elements) {
      const id = el.dataset.visiblePart
      if (!id) continue
      if (!segments.has(id)) segments.set(id, new Set())
      segments.get(id)!.add(el.dataset.visibleSegment || '')
    }
    const check = () => {
      frame = 0
      for (const el of elements) {
        const id = el.dataset.visiblePart
        const marker = revision + ':' + id
        if (id && partIsVisible(el)) {
          if (!seen.current.has(marker)) seen.current.set(marker, new Set())
          seen.current.get(marker)!.add(el.dataset.visibleSegment || '')
        }
        if (id && !reported.current.has(marker) && !pending.current.has(marker) &&
            !failed.current.has(marker) && [...segments.get(id)!].every(s => seen.current.get(marker)?.has(s))) {
          pending.current.add(marker)
          void callback.current(id).then(ok => {
            if (ok) reported.current.add(marker)
            else failed.current.add(marker)
          }, () => failed.current.add(marker)).finally(() => pending.current.delete(marker))
        }
      }
    }
    const schedule = () => {
      if (!frame && !secondFrame) frame = requestAnimationFrame(() => {
        frame = 0
        secondFrame = requestAnimationFrame(() => { secondFrame = 0; check() })
      })
    }
    const observer = new IntersectionObserver(schedule, { threshold: [0.99, 1] })
    const mutations = new MutationObserver(schedule)
    mutations.observe(document.documentElement, { subtree: true, childList: true, attributes: true,
      attributeFilter: ['style', 'class', 'hidden', 'open'] })
    const sizes = new ResizeObserver(schedule)
    sizes.observe(container)
    elements.forEach(el => observer.observe(el))
    document.addEventListener('visibilitychange', schedule)
    document.addEventListener('transitionend', schedule, true)
    document.addEventListener('animationend', schedule, true)
    window.addEventListener('resize', schedule)
    window.addEventListener('scroll', schedule, true)
    schedule()
    return () => {
      observer.disconnect(); mutations.disconnect(); sizes.disconnect()
      cancelAnimationFrame(frame); cancelAnimationFrame(secondFrame)
      document.removeEventListener('visibilitychange', schedule)
      document.removeEventListener('transitionend', schedule, true)
      document.removeEventListener('animationend', schedule, true)
      window.removeEventListener('resize', schedule)
      window.removeEventListener('scroll', schedule, true)
    }
  }, [root, revision, attempt])
  return () => { failed.current.clear(); setAttempt(n => n + 1) }
}
