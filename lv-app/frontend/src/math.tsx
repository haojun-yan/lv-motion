import katex from 'katex'
import {memo} from 'react'

export const InlineMath = memo(function InlineMath({tex, className}: {tex: string; className?: string}) {
  const html = katex.renderToString(tex, {output: 'htmlAndMathml'})
  return <span className={className ? `math-inline ${className}` : 'math-inline'} dangerouslySetInnerHTML={{__html: html}} />
})
