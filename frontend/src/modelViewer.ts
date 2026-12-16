// @google/model-viewer (with three.js) is most of the app's JavaScript, so it is
// loaded only when a 3D model is first shown, not with every page.
let loading: Promise<unknown> | null = null

export function loadModelViewer(): Promise<unknown> {
  if (!loading) {
    loading = import('@google/model-viewer').catch((err) => {
      // Clear cached rejection so subsequent renders can retry after transient failures
      loading = null
      throw err
    })
  }
  return loading
}
