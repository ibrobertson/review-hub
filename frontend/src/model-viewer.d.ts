import type { DetailedHTMLProps, HTMLAttributes } from 'react'

export interface ModelViewerElement extends HTMLElement {
  toDataURL: (type?: string, encoderOptions?: number) => string
  resetTurntableRotation?: () => void
  cameraOrbit?: string
  exposure?: number
}

declare module 'react' {
  namespace JSX {
    interface IntrinsicElements {
      'model-viewer': DetailedHTMLProps<HTMLAttributes<ModelViewerElement>, ModelViewerElement> & {
        src?: string
        alt?: string
        'camera-controls'?: boolean
        'auto-rotate'?: boolean
        'shadow-intensity'?: string
        exposure?: string | number
        'environment-image'?: string
        'interaction-prompt'?: string
        style?: React.CSSProperties
      }
    }
  }
}
