// @google/model-viewer (with three.js) is most of the app's JavaScript, so it is
// loaded only when a 3D model is first shown, not with every page.
let loading: Promise<unknown> | null = null

export function loadModelViewer(): Promise<unknown> {
  loading ??= import('@google/model-viewer')
  return loading
}
