import { BookOpen, Bug, ChevronDown, ClipboardList, FileCheck2, FileText, Gauge, LogOut, Menu,
  Play, ShieldCheck, Sparkles, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, apiPrefix, installSession, items } from './api'
import type { Project, Session } from './api'
import { ActionNotice, Empty, Form, Heading, Input, Loading, Notice, Submit, label, navigate,
  useAction, useLoad, useRoute } from './ui'
import { Overview } from './Overview'
import { Cases, Reviews } from './Cases'
import { Requirements } from './Requirements'
import { Runs } from './Runs'
import { JiraPage, Knowledge, Reports } from './Insights'

const workspace = [
  { id: 'overview', name: 'Overview', icon: Gauge },
  { id: 'cases', name: 'Test cases', icon: ClipboardList },
  { id: 'requirements', name: 'Requirements', icon: Sparkles },
  { id: 'reviews', name: 'Review queue', icon: FileCheck2 },
  { id: 'runs', name: 'Test runs', icon: Play },
]
const insights = [
  { id: 'reports', name: 'Reports', icon: FileText },
  { id: 'knowledge', name: 'Knowledge base', icon: BookOpen },
  { id: 'jira', name: 'Jira', icon: Bug },
]

function Brand() {
  return <div className="brand"><div className="brand-mark"><ShieldCheck size={23} /></div>
    <div><strong>QA Workspace</strong><span>Automation platform</span></div></div>
}

function SignIn({ session, error, retry }: { session?: Session; error?: string; retry: () => void }) {
  const denied = new URLSearchParams(location.search).get('login') === 'retry'
  return <main className="sign-in">
    <div className="sign-in-card"><Brand /><h1>Sign in to QA Workspace</h1>
      <p>Manage test cases, review proposed changes, and investigate test runs.</p>
      {denied && <Notice text="That sign-in attempt could not be completed. Start a new one." />}
      {error && <Notice text={error} />}
      {session?.login_enabled && <a className="button primary" href="/api/v1/session/login">Sign in with your identity provider</a>}
      {session && !session.login_enabled && <Notice kind="info" text="Browser sign-in needs an OpenID Connect client. Configure the dashboard origin and client ID." />}
      {error && <button className="button secondary" onClick={retry}>Retry connection</button>}
      {!session && !error && <Loading />}
    </div>
  </main>
}

export default function App() {
  const [session, setSession] = useState<Session>()
  const [sessionError, setSessionError] = useState('')
  const [selection, setSelection] = useState('')
  const [drawer, setDrawer] = useState(false)
  const route = useRoute()
  const action = useAction()

  function refreshSession() {
    setSessionError('')
    api<Session>(`${apiPrefix}/session`).then(value => { installSession(value); setSession(value) },
      failure => setSessionError(failure.message))
  }

  useEffect(() => {
    refreshSession()
    window.addEventListener('qa-session-expired', refreshSession)
    return () => window.removeEventListener('qa-session-expired', refreshSession)
  }, [])

  const projects = useLoad(session?.authenticated ? session.user.id : '', () => items<Project>(`${apiPrefix}/projects`))
  if (!session?.authenticated) return <SignIn session={session} error={sessionError} retry={refreshSession} />

  const project = projects.data?.find(item => item.id === selection) ?? projects.data?.[0]
  const current = [...workspace, ...insights].find(item => item.id === route.page) ?? workspace[0]
  const initials = session.user.display_name.split(/\s+/).slice(0, 2).map(part => part[0]).join('').toUpperCase()

  function menu(section: string, entries: typeof workspace) {
    return <div className="nav-section"><span className="nav-label">{section}</span>
      {entries.map(entry => <a key={entry.id} href={`#/${entry.id}`}
        className={current.id === entry.id ? 'selected' : ''} aria-current={current.id === entry.id ? 'page' : undefined}
        onClick={() => setDrawer(false)}><entry.icon size={17} strokeWidth={1.85} />{entry.name}</a>)}
    </div>
  }

  function render() {
    if (projects.loading) return <Loading />
    if (projects.error) return <Notice text={projects.error} />
    if (!project) return <><Heading title="Create your QA workspace" /><Empty title="No projects are assigned to your account"
      text={session?.authenticated && session.user.is_instance_operator ? 'Create the first project to organize your test cases.' : 'A project administrator can add your account.'} />
      {session?.authenticated && session.user.is_instance_operator && <div className="card project-create"><ActionNotice action={action} />
        <Form onSubmit={form => action.run(async () => {
          const result = await api<Project>(`${apiPrefix}/projects`, { method: 'POST',
            body: { name: form.get('name'), slug: form.get('slug') } })
          setSelection(result.id); projects.refresh(); navigate('overview')
        })}><Input title="Project name" name="name" placeholder="Checkout QA" />
          <Input title="Project slug" name="slug" placeholder="checkout-qa" /><Submit busy={action.active}>Create project</Submit></Form>
      </div>}</>
    const key = `${project.id}:${route.page}:${route.id ?? ''}`
    switch (current.id) {
      case 'cases': return <Cases key={key} project={project} id={route.id} />
      case 'requirements': return <Requirements key={key} project={project} id={route.id} />
      case 'reviews': return <Reviews key={key} project={project} id={route.id} />
      case 'runs': return <Runs key={key} project={project} id={route.id} userId={session?.authenticated ? session.user.id : ''} />
      case 'reports': return <Reports key={key} project={project} id={route.id} />
      case 'knowledge': return <Knowledge key={key} project={project} />
      case 'jira': return <JiraPage key={key} project={project} id={route.id} />
      default: return <Overview key={project.id} project={project} />
    }
  }

  return <div className="app-shell">
    {drawer && <button className="drawer-overlay" aria-label="Close navigation" onClick={() => setDrawer(false)} />}
    <aside className={`sidebar ${drawer ? 'open' : ''}`}>
      <div className="sidebar-brand"><Brand /><button className="icon-button mobile-only" aria-label="Close navigation" onClick={() => setDrawer(false)}><X size={20} /></button></div>
      <nav aria-label="Workspace navigation">{menu('Workspace', workspace)}{menu('Evidence', insights)}</nav>
      <div className="sidebar-user">
        <div className="avatar">{initials}</div><span><strong>{session.user.display_name}</strong><small>{label(project?.role ?? 'signed in')}</small></span>
        <button className="icon-button" aria-label="Sign out" title="Sign out" onClick={() => action.run(async () => {
          await api(`${apiPrefix}/session/logout`, { method: 'POST' }); refreshSession()
        })}><LogOut size={17} /></button>
      </div>
    </aside>
    <div className="app-main">
      <header className="topbar">
        <div className="breadcrumbs">
          <button className="icon-button mobile-only" aria-label="Open navigation" onClick={() => setDrawer(true)}><Menu size={22} /></button>
          <span>Workspace</span><span className="crumb-divider">/</span><strong>{current.name}</strong>
        </div>
        {project && <div className="project-select"><span className="project-dot" />
          <select aria-label="Active project" value={project.id} onChange={event => { setSelection(event.target.value); navigate('overview') }}>
            {projects.data?.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select><ChevronDown size={14} /></div>}
      </header>
      <main className="content">{action.error && !project && <Notice text={action.error} />}{render()}</main>
    </div>
  </div>
}
