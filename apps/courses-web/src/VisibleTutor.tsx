import { useEffect, useRef } from 'react'
import TutorText from './TutorText'

type Props = {
  text: string
  offset?: number
  onVisible?: (from: number, to: number) => void
}

// Report only complete, visible pieces of the rendered text. Raw offsets stay
// stable across reloads and preserve the source text's Markdown boundaries.
function pieces(text: string, offset: number) {
  const result: { text: string; from: number; to: number }[] = []
  let start = 0
  while (start < text.length) {
    let end = Math.min(start + 280, text.length)
    if (end < text.length) {
      const prefix = text.slice(start, end)
      const sentence = Math.max(prefix.lastIndexOf('. '), prefix.lastIndexOf('\n'))
      const space = prefix.lastIndexOf(' ')
      const cut = sentence >= 100 ? sentence : space
      if (cut > 0) end = start + cut + 1
    }
    result.push({ text: text.slice(start, end), from: offset + start, to: offset + end })
    start = end
  }
  return result
}

export default function VisibleTutor({ text, offset = 0, onVisible }: Props) {
  const root = useRef<HTMLDivElement>(null)
  const callback = useRef(onVisible)
  callback.current = onVisible
  const chunks = pieces(text, offset)
  useEffect(() => {
    if (!root.current || !callback.current || !('IntersectionObserver' in window)) return
    const elements = [...root.current.querySelectorAll<HTMLElement>('[data-from]')]
    const check = (element: HTMLElement) => {
      if (document.visibilityState !== 'visible') return
      const r = element.getBoundingClientRect()
      if (r.width && r.height && r.top >= 0 && r.left >= 0 &&
          r.bottom <= window.innerHeight && r.right <= window.innerWidth)
        callback.current?.(Number(element.dataset.from), Number(element.dataset.to))
    }
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.intersectionRatio >= 0.99) check(entry.target as HTMLElement)
    }, { threshold: [0.99, 1] })
    elements.forEach(el => observer.observe(el))
    const visible = () => {
      if (document.visibilityState === 'visible') {
        elements.forEach(el => { observer.unobserve(el); observer.observe(el) })
      }
    }
    document.addEventListener('visibilitychange', visible)
    return () => { observer.disconnect(); document.removeEventListener('visibilitychange', visible) }
  }, [text, offset, !!onVisible])
  return <div ref={root} className="lc-visible-tutor">{chunks.map(c =>
    <div key={c.from} data-from={c.from} data-to={c.to}>
      <TutorText text={c.text}/>
    </div>)}</div>
}
