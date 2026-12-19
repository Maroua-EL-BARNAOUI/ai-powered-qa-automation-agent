import { AlertCircle, ArrowLeft, Check, ChevronRight, CircleHelp, LoaderCircle, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'

export const label = (input: string) => input.replaceAll('_', ' ').replace(/^./, letter => letter.toUpperCase())
export const short = (id: string) => id.slice(0, 8)
export const percent = (value: number | null) => value === null ? '—' : `${Math.round(value * 100)}%`
export const date = (value: string | null) => value ? new Intl.DateTimeFormat(undefined, {
  month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
}).format(new Date(value)) : '—'
export const cleanLines = (value: FormDataEntryValue | null) => `${value ?? ''}`.split(/\r?\n/).map(row => row.trim()).filter(Boolean)
export const field = (form: FormData, name: string) => `${form.get(name) ?? ''}`.trim()
export const navigate = (path: string) => { window.location.hash = `/${path}` }

export function useRoute() {
  const read = () => {
    const [page, id] = window.location.hash.replace(/^#\/?/, '').split('/')
    return { page: page || 'overview', id }
  }
  const [route, setRoute] = useState(read)
  useEffect(() => {
    const change = () => setRoute(read())
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  return route
}

export function useLoad<T>(key: string, fetcher: () => Promise<T>) {
  const [signal, setSignal] = useState(0)
  const [state, setState] = useState<{ key?: string; data?: T; error?: string }>({})
  const ref = useRef(fetcher)
  ref.current = fetcher
  useEffect(() => {
    let alive = true
    if (key) ref.current().then(
      data => { if (alive) setState({ key, data }) },
      error => { if (alive) setState({ key, error: message(error) }) },
    )
    return () => { alive = false }
  }, [key, signal])
  const shown = state.key === key ? state : {}
  return { ...shown, loading: Boolean(key) && shown.data === undefined && !shown.error,
    refresh: () => setSignal(previous => previous + 1) }
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Try again.'
}

export function useAction() {
  const [active, setActive] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  async function run<T>(fn: () => Promise<T>, confirmation = '') {
    setActive(true); setError(''); setSuccess('')
    try {
      const result = await fn()
      setSuccess(confirmation)
      return result
    } catch (failure) {
      setError(message(failure))
      return undefined
    } finally {
      setActive(false)
    }
  }
  return { active, error, success, run, clear: () => { setError(''); setSuccess('') } }
}

export function Notice({ text, kind = 'error' }: { text?: string; kind?: 'error' | 'success' | 'info' }) {
  if (!text) return null
  const Icon = kind === 'error' ? AlertCircle : kind === 'success' ? Check : CircleHelp
  return <div className={`notice ${kind}`} role={kind === 'error' ? 'alert' : 'status'}><Icon size={17} /><span>{text}</span></div>
}

export function ActionNotice({ action }: { action: { error?: string; success?: string } }) {
  return <><Notice text={action.error} /><Notice text={action.success} kind="success" /></>
}
export function Loading() {
  return <div className="loading" role="status"><LoaderCircle size={18} className="spin" /> Loading…</div>
}
export function Empty({ title, text, action }: { title: string; text?: string; action?: ReactNode }) {
  return <div className="empty"><strong>{title}</strong>{text && <p>{text}</p>}{action}</div>
}

export function Badge({ value }: { value: string }) {
  const positive = ['passed', 'approved', 'completed', 'ready', 'created', 'valid', 'committed', 'confirm']
  const negative = ['failed', 'errored', 'rejected', 'invalid', 'critical', 'outcome_unknown']
  const warning = ['pending', 'queued', 'running', 'awaiting_review', 'awaiting_clarification', 'high', 'interrupted', 'submitting']
  const tone = positive.includes(value) ? 'good' : negative.includes(value) ? 'bad' : warning.includes(value) ? 'warn' : 'muted'
  return <span className={`badge ${tone}`}><i />{label(value)}</span>
}

export function Heading({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return <header className="page-heading"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {actions && <div className="actions">{actions}</div>}</header>
}

export function Card({ title, description, aside, children, className = '' }: {
  title?: string; description?: string; aside?: ReactNode; children: ReactNode; className?: string
}) {
  return <section className={`card ${className}`}>
    {(title || aside) && <header className="card-header"><div>{title && <h2>{title}</h2>}{description && <p>{description}</p>}</div>{aside}</header>}
    {children}</section>
}

export function Table({ headings, children }: { headings: string[]; children: ReactNode }) {
  return <div className="table-wrap"><table><thead><tr>{headings.map(item => <th key={item} scope="col">{item || <span className="sr-only">Actions</span>}</th>)}</tr></thead>
    <tbody>{children}</tbody></table></div>
}

export function RowLink({ text, path }: { text: string; path: string }) {
  return <a className="row-link" href={`#/${path}`}>{text}<ChevronRight size={14} /></a>
}
export function Back({ path, text }: { path: string; text: string }) {
  return <a className="back" href={`#/${path}`}><ArrowLeft size={16} />{text}</a>
}

export function Modal({ title, description, onClose, children }: {
  title: string; description?: string; onClose: () => void; children: ReactNode
}) {
  const modal = useRef<HTMLDialogElement>(null)
  useEffect(() => { modal.current?.showModal() }, [])
  return <dialog ref={modal} className="modal" aria-label={title}
    onCancel={event => { event.preventDefault(); onClose() }}>
    <header><div><h2>{title}</h2>{description && <p>{description}</p>}</div>
      <button type="button" className="icon-button" onClick={onClose} aria-label="Close dialog"><X size={20} /></button>
    </header>
    <div className="modal-body">{children}</div>
  </dialog>
}

export function Form({ onSubmit, children }: { onSubmit: (data: FormData) => void; children: ReactNode }) {
  const handle = (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); onSubmit(new FormData(event.currentTarget)) }
  return <form className="form" onSubmit={handle}>{children}</form>
}

export function Input({ name, title, placeholder, value, required = true }: {
  name: string; title: string; placeholder?: string; value?: string; required?: boolean
}) {
  return <label className="field">{title}<input name={name} defaultValue={value} placeholder={placeholder} required={required} /></label>
}
export function Textarea({ name, title, placeholder, value, required = true, rows = 3 }: {
  name: string; title: string; placeholder?: string; value?: string; required?: boolean; rows?: number
}) {
  return <label className="field">{title}<textarea name={name} rows={rows} defaultValue={value} placeholder={placeholder} required={required} /></label>
}
export function Select({ name, title, options, value, optional = false }: {
  name: string; title: string; options: { value: string; label: string }[]; value?: string; optional?: boolean
}) {
  return <label className="field">{title}<select name={name} aria-label={title} defaultValue={value ?? ''} required={!optional}>
    <option value="" disabled={!optional}>{optional ? 'None' : 'Select an option'}</option>
    {options.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
  </select></label>
}
export function Submit({ busy, children }: { busy: boolean; children: ReactNode }) {
  return <button type="submit" className="button primary" disabled={busy}>
    {busy && <LoaderCircle size={16} className="spin" />}{children}</button>
}
export function JsonView({ data }: { data: unknown }) {
  return <pre className="json-view">{JSON.stringify(data, null, 2)}</pre>
}
