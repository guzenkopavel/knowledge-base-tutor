export type ToolCapability = 'manual-frames' | 'numeric-position' | 'static-plot' | 'input.interval' |
  'input.event' | 'text-view' | 'input.text' | 'case.view' | 'motion.time'

// Report browser interfaces actually available to the lesson surface. A
// reduced-motion preference keeps manual controls available.
export function lessonCapabilities(): ToolCapability[] {
  if (typeof window === 'undefined' || typeof document === 'undefined') return []
  const caps: ToolCapability[] = []
  const input = typeof KeyboardEvent === 'function' || typeof PointerEvent === 'function'
  const svg = typeof SVGSVGElement === 'function'
  const range = document.createElement('input')
  range.type = 'range'
  const numeric = document.createElement('input')
  numeric.type = 'number'
  if (typeof document.createElement('p').getBoundingClientRect === 'function') caps.push('text-view')
  if (input && typeof HTMLTextAreaElement === 'function') caps.push('input.text')
  if (typeof HTMLSelectElement === 'function' && input) caps.push('input.event')
  if (typeof HTMLSelectElement === 'function') caps.push('case.view')
  if (svg && typeof SVGSVGElement.prototype.getScreenCTM === 'function') caps.push('static-plot')
  if (input && range.type === 'range' && svg) caps.push('manual-frames')
  if (input && numeric.type === 'number') caps.push('numeric-position', 'input.interval')
  if (input && svg && typeof requestAnimationFrame === 'function' && typeof matchMedia === 'function' &&
      !matchMedia('(prefers-reduced-motion: reduce)').matches) caps.push('motion.time')
  return caps
}
