import { useState, ReactNode, createContext, useContext } from 'react'
import { errMessage } from './api'

type ToastKind = 'ok' | 'error' | 'info'
interface ToastItem { id: number; kind: ToastKind; message: string }

const ToastContext = createContext<{ push(kind: ToastKind, message: string): void } | null>(null)
let nextId = 1

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])

  function push(kind: ToastKind, message: string) {
    const id = nextId++
    setItems((prev) => [...prev, { id, kind, message }])
    window.setTimeout(() => {
      setItems((prev) => prev.filter((t) => t.id !== id))
    }, 4200)
  }

  return (
    <ToastContext.Provider value={{ push }}>
      {children}
      {items.length > 0 && (
        <div className="toast-stack" role="status" aria-live="polite">
          {items.map((t) => (
            <div key={t.id} className={`toast ${t.kind === 'error' ? 'error' : t.kind === 'ok' ? 'ok' : ''}`}>
              {t.message}
            </div>
          ))}
        </div>
      )}
    </ToastContext.Provider>
  )
}

export function useToast() {
  const ctx = useContext(ToastContext)
  if (!ctx) throw new Error('useToast must be used inside ToastProvider')
  return ctx
}

export function useAsyncAction() {
  const [busy, setBusy] = useState(false)
  const toast = useToast()
  async function run<T>(fn: () => Promise<T>, successMessage?: string): Promise<T | undefined> {
    setBusy(true)
    try {
      const result = await fn()
      if (successMessage) toast.push('ok', successMessage)
      return result
    } catch (err) {
      toast.push('error', errMessage(err))
      return undefined
    } finally {
      setBusy(false)
    }
  }
  return { busy, run }
}
