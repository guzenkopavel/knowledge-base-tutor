import { Fragment } from 'react'

// Render a small, safe subset of Markdown and common fractions as React nodes.
// HTML and links are always text, so tutor output cannot execute code.
function inline(text: string) {
  const tokens = text.split(/(\*\*[^*]+\*\*|`[^`]+`|\$[^$]+\$|\\frac\{[^{}]+\}\{[^{}]+\})/g)
  return tokens.map((token, i) => {
    if (token.startsWith('**') && token.endsWith('**')) return <strong key={i}>{token.slice(2, -2)}</strong>
    if (token.startsWith('`') && token.endsWith('`')) return <code key={i}>{token.slice(1, -1)}</code>
    const math = token.replace(/^\$|\$$/g, '')
    const fraction = math.match(/^\\frac\{([^{}]+)\}\{([^{}]+)\}$/)
    if (fraction) return <span key={i} className="lc-fraction" role="math" aria-label={fraction[1] + ' / ' + fraction[2]}>
      <span>{fraction[1]}</span><span>{fraction[2]}</span>
    </span>
    if (token.startsWith('$') && token.endsWith('$')) return <code key={i}>{math}</code>
    return <Fragment key={i}>{token}</Fragment>
  })
}

export default function TutorText({ text }: { text: string }) {
  return <div className="lc-tutor-text">{text.split(/\n\s*\n/).filter(Boolean).map((block, i) => {
    const lines = block.split('\n')
    if (lines.every(line => /^\s*[-*]\s+/.test(line)))
      return <ul key={i}>{lines.map((line, n) => <li key={n}>{inline(line.replace(/^\s*[-*]\s+/, ''))}</li>)}</ul>
    return <div key={i}>{lines.map((line, n) => <div key={n}>{inline(line.replace(/^\s*#{1,6}\s+/, ''))}</div>)}</div>
  })}</div>
}
