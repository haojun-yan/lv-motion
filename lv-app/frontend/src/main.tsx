import { createRoot } from 'react-dom/client'
import App from './App'
import { renderVideo } from './video'
import 'katex/dist/katex.min.css'
import './styles.css'
import './math.css'

if (new URLSearchParams(location.search).has('render')) {
  void renderVideo()
} else {
  createRoot(document.getElementById('root')!).render(<App />)
}

