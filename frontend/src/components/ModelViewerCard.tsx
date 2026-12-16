import { useEffect, useRef, useState } from 'react'
import { Box, Camera, Download, RotateCw, Sun } from 'lucide-react'
import type { MediaItem } from '../types'
import type { ModelViewerElement } from '../model-viewer'
import { loadModelViewer } from '../modelViewer'

interface ModelViewerCardProps {
  media: MediaItem
  onCaptureRedline: (dataUrl: string, media: MediaItem) => void
}

export function ModelViewerCard({ media, onCaptureRedline }: ModelViewerCardProps) {
  const viewerRef = useRef<ModelViewerElement>(null)
  const [loadErr, setLoadErr] = useState('')
  const [captureErr, setCaptureErr] = useState('')

  useEffect(() => {
    let active = true
    setLoadErr('')
    loadModelViewer().catch(() => {
      if (active) setLoadErr('Could not load the 3D viewer. You can still download the model.')
    })
    return () => {
      active = false
    }
  }, [])
  const [autoRotate, setAutoRotate] = useState(true)
  const [exposure, setExposure] = useState(1.1)
  const [bg, setBg] = useState<'#141517' | '#6e7278' | '#f0ede7'>('#141517')

  const captureAngle = () => {
    setCaptureErr('')
    const el = viewerRef.current
    if (!el || typeof el.toDataURL !== 'function') {
      setCaptureErr('3D viewer is still loading — try again in a moment.')
      return
    }
    try {
      const dataUrl = el.toDataURL('image/png')
      onCaptureRedline(dataUrl, media)
    } catch {
      setCaptureErr('Could not capture this 3D angle yet — wait for the model to finish rendering.')
    }
  }

  return (
    <div className="model-card">
      <div className="model-card-bar">
        <Box size={15} color="var(--blue)" />
        <strong>{media.caption || media.filename}</strong>
        <span className="muted mono" style={{ fontSize: 11 }}>{media.filename}</span>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
          <button
            type="button"
            className={`btn sm ${autoRotate ? 'selected' : ''}`}
            onClick={() => setAutoRotate((r) => !r)}
            title="Toggle turntable rotation"
          >
            <RotateCw size={12} /> Spin
          </button>
          <button
            type="button"
            className="btn sm"
            onClick={() => setExposure((e) => (e > 1.5 ? 0.7 : +(e + 0.4).toFixed(1)))}
            title="Cycle lighting exposure"
          >
            <Sun size={12} /> {exposure}x
          </button>
          <select
            aria-label="3D background"
            value={bg}
            onChange={(e) => setBg(e.target.value as '#141517' | '#6e7278' | '#f0ede7')}
            style={{ height: 26, padding: '0 6px', fontSize: 11 }}
          >
            <option value="#141517">Dark</option>
            <option value="#6e7278">Gray</option>
            <option value="#f0ede7">Light</option>
          </select>
          <button type="button" className="btn sm amber" onClick={captureAngle} title="Snapshot current 3D angle and draw redlines">
            <Camera size={12} /> Redline Angle
          </button>
          <a className="btn ghost sm" href={media.url} download={media.filename} title="Download 3D file">
            <Download size={12} />
          </a>
        </div>
      </div>
      {captureErr && (
        <div role="alert" style={{ padding: '6px 12px', fontSize: 12, color: 'var(--amber)' }}>
          {captureErr}
        </div>
      )}
      <div className="model-stage" style={{ background: bg }}>
        {loadErr ? (
          <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-muted)' }}>
            {loadErr}
          </div>
        ) : (
          <model-viewer
            ref={viewerRef}
            src={media.url}
            alt={media.caption || media.filename}
            camera-controls
            auto-rotate={autoRotate || undefined}
            shadow-intensity="0.8"
            exposure={exposure}
            style={{ width: '100%', height: '380px' }}
          />
        )}
      </div>
    </div>
  )
}
