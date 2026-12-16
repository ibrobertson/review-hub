import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'

interface Props {
  open: boolean
  onClose: () => void
  title?: ReactNode
  ariaLabel?: string
  busy?: boolean
  maxWidth?: number | string
  backdropClassName?: string
  modalClassName?: string
  showClose?: boolean
  headerExtra?: ReactNode
  footer?: ReactNode
  children: ReactNode
}

/** Shared accessible modal shell with Escape handling, busy lock, backdrop close, and focus restoration. */
export function Modal({
  open,
  onClose,
  title,
  ariaLabel,
  busy = false,
  maxWidth,
  backdropClassName = '',
  modalClassName = '',
  showClose = true,
  headerExtra,
  footer,
  children,
}: Props) {
  const prevFocusRef = useRef<HTMLElement | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return
    prevFocusRef.current = document.activeElement as HTMLElement | null
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) {
        e.preventDefault()
        onCloseRef.current()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      prevFocusRef.current?.focus?.()
    }
  }, [open, busy])

  if (!open) return null

  return (
    <div
      className={`modal-backdrop ${backdropClassName}`.trim()}
      onClick={() => {
        if (!busy) onClose()
      }}
    >
      <div
        className={`modal ${modalClassName}`.trim()}
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel}
        style={maxWidth !== undefined ? { maxWidth } : undefined}
        onClick={(e) => e.stopPropagation()}
      >
        {(title || showClose || headerExtra) && (
          <div className="modal-head">
            {title && <h3>{title}</h3>}
            {headerExtra}
            {showClose && (
              <button
                type="button"
                className="btn sm ghost"
                disabled={busy}
                onClick={onClose}
                aria-label="Close"
              >
                <X size={15} />
              </button>
            )}
          </div>
        )}
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-actions">{footer}</div>}
      </div>
    </div>
  )
}
