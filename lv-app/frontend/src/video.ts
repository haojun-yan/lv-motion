import { createFrameRenderer, type Surfaces, type SurfaceMode, type ViewSettings } from './scene'
import { meshResource } from './bridge'

export async function renderVideo() {
  async function finish(error?: string) {
    const message = {done:true, error}
    document.title = 'LV_RENDER ' + JSON.stringify(message)
  }
  let renderer: ReturnType<typeof createFrameRenderer> | undefined
  try {
    const configResponse = await fetch('data/config')
    if (!configResponse.ok) throw new Error('Cannot read video settings.')
    const {settings, surface, frames, bounds} = await configResponse.json() as {
      settings: ViewSettings; surface: SurfaceMode; frames: number; bounds: number[]
    }
    const extent = {positions: bounds, indices: []}
    renderer = createFrameRenderer(settings, surface, [{endo: extent, epi: extent}])
    const topology = await Promise.all(['endo','epi'].map(s => meshResource('topology',{surface:s})))
    for (let index = 0; index < frames; ++index) {
      const response = await fetch('data/positions?index=' + index)
      if (!response.ok) throw new Error((await response.json()).error)
      const coordinates = new Float64Array(await response.arrayBuffer())
      const mesh = (i: number, start: number) => ({
        positions: Array.from(coordinates.subarray(start, start + topology[i].positions.length)),
        indices: topology[i].indices,
      })
      const surfaces: Surfaces = {endo: mesh(0,0), epi: mesh(1,topology[0].positions.length)}
      const blob = await renderer.render(surfaces, index / (frames - 1))
      const written = await fetch('data/frame?index=' + index, {method:'POST', body:blob})
      if (!written.ok) throw new Error((await written.json()).error)
    }
    await finish()
  } catch (e) { await finish((e as Error).message) }
  finally { renderer?.dispose() }
}

