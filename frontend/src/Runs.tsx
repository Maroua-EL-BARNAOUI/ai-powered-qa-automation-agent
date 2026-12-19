import { Download, Play, Plus, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, canEdit, canReview, download, items, projectPath, versioned } from './api'
import type { Attempt, Binding, Environment, Finding, Group, Project, Requirement, Run, RunItem, Summary, TestCase } from './api'
import { ActionNotice, Back, Badge, Card, Empty, Form, Heading, Input, Loading, Modal, Notice, RowLink,
  Select, Submit, Table, Textarea, date, field, label, navigate, percent, short, useAction, useLoad } from './ui'

export function Runs({ project, id, userId }: { project: Project; id?: string; userId: string }) {
  if (id === 'new') return <QueueRun project={project} />
  if (id) return <RunDetail project={project} id={id} userId={userId} />
  return <RunList project={project} />
}

function RunList({ project }: { project: Project }) {
  const scope = projectPath(project.id)
  const runs = useLoad(scope, () => items<Run>(`${scope}/runs`))
  const environments = useLoad(scope, () => items<Environment>(`${scope}/environments`))
  const [setup, setSetup] = useState(false)
  const action = useAction()
  return <>
    <Heading title="Test runs" description="Launch approved tests and inspect recorded browser outcomes."
      actions={<>{project.role === 'project_admin' && <button className="button secondary" onClick={() => setSetup(true)}><Plus size={16} />New environment</button>}
        {canReview(project.role) && <a className="button primary" href="#/runs/new"><Play size={15} />New run</a>}</>} />
    <Notice text={runs.error || environments.error} />
    <Card title="Execution history" aside={<button className="icon-button" onClick={runs.refresh} aria-label="Refresh runs"><RefreshCw size={16} /></button>}>
      {runs.loading ? <Loading /> : runs.data?.length ? <Table headings={['Run', 'State', 'Passed', 'Failed', 'Queued', '']}>
        {[...runs.data].sort((a,b) => b.queued_at.localeCompare(a.queued_at)).map(run => <tr key={run.id}>
          <td><strong>Run {short(run.id)}</strong></td><td><Badge value={run.state}/></td>
          <td>{run.counts.passed}</td><td>{run.counts.failed}</td><td>{date(run.queued_at)}</td>
          <td><RowLink text="Inspect" path={`runs/${run.id}`} /></td></tr>)}</Table> : <Empty title="No scheduled runs" />}
    </Card>
    <Card title="Test environments">
      {environments.data?.length ? <Table headings={['Environment', 'Target', 'Browser', 'State']}>
        {environments.data.map(row => <tr key={row.id}><td><strong>{row.name}</strong></td><td>{label(row.target)}</td>
          <td>{label(row.browser)}</td><td><Badge value={row.enabled ? 'ready' : 'disabled'} /></td></tr>)}
      </Table> : <Empty title="No environments configured" />}
    </Card>
    {setup && <Modal title="New test environment" onClose={() => { setSetup(false); action.clear() }}>
      <ActionNotice action={action} />
      <Form onSubmit={form => action.run(async () => {
        await api(`${scope}/environments`, {method:'POST', body:{slug:field(form,'slug'),name:field(form,'name'),target:'demo_cart'}})
        setSetup(false); environments.refresh()
      })}><Input title="Environment name" name="name" placeholder="Checkout demo" /><Input title="Slug" name="slug" placeholder="checkout-demo" />
        <Submit busy={action.active}>Create environment</Submit>
      </Form>
    </Modal>}
  </>
}

function QueueRun({project}: {project:Project}) {
  const scope = projectPath(project.id)
  const action = useAction()
  const sources = useLoad(scope, () => Promise.all([
    items<Environment>(`${scope}/environments`), items<Group>(`${scope}/suites`),
    items<TestCase>(`${scope}/cases`), items<Requirement>(`${scope}/requirements`),
  ]))
  const [selection, setSelection] = useState('')
  const [mode, setMode] = useState('case')
  const [envs, suites, cases, requirements] = sources.data ?? [[],[],[],[]]
  const chosen = cases.find(item => item.id === selection)
  const bindingPath = chosen?.approved_revision_id ? `${scope}/cases/${chosen.id}/revisions/${chosen.approved_revision_id}/bindings` : ''
  const bindings = useLoad(bindingPath, () => items<Binding>(bindingPath))
  return <>
    <Back path="runs" text="Test runs" />
    <Heading title="New browser run" description="The worker executes approved case revisions and their approved automation bindings." />
    <Notice text={sources.error || bindings.error} /><ActionNotice action={action} />
    <Card title="Run configuration"><div className="card-body">
      {sources.loading ? <Loading /> : !canReview(project.role) ? <Empty title="Reviewer permission required" />
        : !envs.some(row => row.enabled) ? <Empty title="An active environment is required" action={<a className="button secondary" href="#/runs">Open environments</a>} />
        : <Form onSubmit={form => action.run(async () => {
          const req = field(form,'requirement')
          const body = {
            environment_id: field(form,'environment'), requirement_revision_ids: req ? [req] : [],
            ...(mode === 'suite' ? {suite_id:field(form,'suite')} : {
              items:[{case_revision_id:chosen?.approved_revision_id,binding_id:field(form,'binding')}],
            }),
          }
          const queued = await api<{id:string}>(`${scope}/runs`, {method:'POST',idempotent:true,body})
          navigate(`runs/${queued.id}`)
        })}>
          <Select title="Environment" name="environment" options={envs.filter(item=>item.enabled).map(row=>({value:row.id,label:row.name}))} />
          <label className="field">Select by<select value={mode} onChange={event=>setMode(event.target.value)}>
            <option value="case">Individual test case</option><option value="suite">Test suite</option></select></label>
          {mode === 'suite' ? <Select name="suite" title="Test suite" options={suites.map(row=>({value:row.id,label:row.name}))} />
            : <><label className="field">Approved test case<select aria-label="Approved test case" value={selection} onChange={e=>setSelection(e.target.value)} required>
              <option disabled value="">Select a case</option>{cases.filter(row=>row.approved_revision_id).map(row=>
                <option key={row.id} value={row.id}>{row.key} · {row.description}</option>)}</select></label>
              <Select key={bindingPath} name="binding" title="Approved binding"
                options={(bindings.data ?? []).filter(row=>row.review_state==='approved').map(row=>({value:row.id,label:`Binding ${row.binding_version}`}))} />
              {chosen && bindings.data?.every(row=>row.review_state!=='approved') && <Notice kind="info" text="This case needs an approved automation binding." />}
            </>}
          <Select title="Requirement for coverage" name="requirement" optional options={requirements.map(row=>({value:row.latest_revision_id,label:row.title}))} />
          <Submit busy={action.active}>Queue run</Submit>
        </Form>}
    </div></Card>
  </>
}

function RunDetail({project,id,userId}: {project:Project;id:string;userId:string}) {
  const scope = projectPath(project.id)
  const path = `${scope}/runs/${id}`
  const [attemptId,setAttemptId] = useState('')
  const current = useLoad(path, () => Promise.all([
    api<Run>(path), api<Summary>(`${path}/summary`), items<RunItem>(`${path}/items`), items<TestCase>(`${scope}/cases`),
  ]))
  const action = useAction()
  const run = current.data?.[0], summary = current.data?.[1]
  const active = run?.state === 'running' || run?.state === 'queued'
  useEffect(() => {
    if (!active) return
    const timer = setInterval(current.refresh, 2500)
    return () => clearInterval(timer)
  }, [active])
  return <>
    <Back path="runs" text="Test runs" />
    <Heading title={`Run ${short(id)}`} description={run ? `Queued ${date(run.queued_at)}` : undefined}
      actions={<>{run && <Badge value={run.state} />}
        <button className="button secondary" onClick={current.refresh}><RefreshCw size={16} />Refresh</button>
        {active && canReview(project.role) && (run?.requested_by === userId || project.role==='project_admin') &&
          <button className="button secondary" onClick={() => action.run(async () => {
            await api(`${path}/cancel`,{method:'POST'}); current.refresh()
          },'Cancellation requested.')}>Cancel run</button>}
        {run && !active && canReview(project.role) && <button className="button primary" onClick={() => action.run(async () => {
          const response=await api<{id:string}>(`${path}/reports`,{method:'POST',idempotent:true}); navigate(`reports/${response.id}`)
        })}>Generate report</button>}</>} />
    <Notice text={current.error} /><ActionNotice action={action} />
    {current.loading && <Loading />}
    {summary && <><div className="metrics compact">
      {[['Pass rate',percent(summary.pass_rate)],['Failure rate',percent(summary.failure_rate)],
        ['Requirement coverage',percent(summary.required_coverage)],['Exercised coverage',percent(summary.exercised_coverage)]].map(([name,value])=>
        <div className="metric" key={name}><span>{name}</span><strong>{value}</strong></div>)}
      </div>
      <Card title="Case outcomes" description={`${summary.critical_failures.length} critical failures or errors`}>
        <Table headings={['Case','Priority','Outcome','']}>{current.data?.[2].map(row => {
          const associated = current.data?.[3].find(item=>item.id===row.case_id)
          return <tr key={row.id}><td><a className="table-title" href={`#/cases/${row.case_id}`}>{associated?.key ?? short(row.case_id)}</a>
            {associated && <small>{associated.description}</small>}</td><td><Badge value={row.priority}/></td>
            <td><Badge value={row.status}/>{row.reason && <small>{label(row.reason)}</small>}</td>
            <td>{row.attempt_id && <button className="button text" onClick={()=>setAttemptId(row.attempt_id!)}>View evidence</button>}</td></tr>
        })}</Table>
      </Card>
    </>}
    {attemptId && <AttemptEvidence key={attemptId} project={project} id={attemptId} close={()=>setAttemptId('')} />}
  </>
}

function AttemptEvidence({project,id,close}: {project:Project;id:string;close:()=>void}) {
  const scope = projectPath(project.id)
  const path = `${scope}/attempts/${id}`
  const capture = useLoad(path, () => Promise.all([api<Attempt>(path),items<Finding>(`${path}/analyses`)]))
  const action = useAction()
  const [log,setLog] = useState(false)
  const attempt = capture.data?.[0]
  const failed = attempt?.status === 'failed' || attempt?.status === 'errored'
  const findings = [...(capture.data?.[1] ?? [])].reverse()
  return <Modal title="Execution evidence" description={`Attempt ${short(id)}`} onClose={close}>
    <ActionNotice action={action} /><Notice text={capture.error} />{capture.loading && <Loading />}
    {attempt && <>
      <div className="detail-header"><Badge value={attempt.status} /><strong>{attempt.duration_ms} ms</strong></div>
      {attempt.detail && <pre className="json-view">{attempt.detail}</pre>}
      <div className="actions evidence-actions">{attempt.artifacts.map(item=><button key={item.id} className="button secondary"
        onClick={()=>action.run(()=>download(item.content_url,`qa-${short(id)}-${item.kind}.${item.kind==='screenshot'?'png':item.kind==='trace'?'zip':'json'}`))}>
        <Download size={15}/>{label(item.kind)}</button>)}</div>
      <Table headings={['Step','Result','Duration']}>{attempt.steps.map(row=><tr key={row.position}><td>{row.position}. {label(row.action)}</td>
        <td><Badge value={row.status}/></td><td>{row.duration_ms} ms</td></tr>)}</Table>
      {failed && <div className="subsection">
        <div className="detail-header"><strong>Failure analysis</strong>
          <button className="button text" onClick={capture.refresh}>Refresh</button></div>
        {findings.length ? findings.map(finding=><div key={finding.id} className="finding">
          <Badge value={finding.result?.category ?? finding.state} />
          {finding.result && <><p>{finding.result.rationale}</p><p><strong>Verify</strong> {finding.result.verification}</p>
            <p className="evidence-refs">{finding.result.evidence_ids.join(' · ')}</p></>}
          {finding.citations.map(cite=><blockquote key={cite.id}>{cite.excerpt}<cite>{cite.source_title} · v{cite.version}</cite></blockquote>)}
          {finding.state==='ready' && canReview(project.role) && !finding.review && <Form onSubmit={form => action.run(async () => {
            const endpoint = `${scope}/failure-analyses/${finding.id}`
            const loaded = await versioned<Finding>(endpoint)
            await api(endpoint,{method:'PATCH',version:loaded.etag,body:{decision:field(form,'decision'),note:field(form,'note')}})
            capture.refresh()
          },'Finding review saved.')}><Select title="Finding decision" name="decision" options={[
            {value:'confirm',label:'Confirm'},{value:'reject',label:'Reject'},
          ]}/><Input title="Review note" name="note" /><Submit busy={action.active}>Record finding review</Submit></Form>}
        </div>) : <p className="muted">The analysis worker can investigate this attempt.</p>}
        <div className="actions">
          {canEdit(project.role) && <button className="button secondary" onClick={()=>setLog(!log)}>{log?'Close log form':'Attach app log'}</button>}
          {canReview(project.role) && <button className="button secondary" onClick={()=>action.run(async ()=>{
            await api(`${path}/analyses`,{method:'POST',idempotent:true}); capture.refresh()
          },'Failure analysis queued.')}>Queue analysis</button>}
          {canEdit(project.role) && <a className="button secondary" href={`#/jira/new-${id}`} onClick={close}>Draft Jira bug</a>}
        </div>
        {log && <Form onSubmit={form=>action.run(async()=>{
          await api(`${path}/logs`,{method:'POST',body:{source:field(form,'source'),request_ref:field(form,'reference')||null,text:field(form,'log')}})
          setLog(false)
        },'Application log attached.')}><Input title="Log source" name="source" /><Input title="Request reference" name="reference" required={false}/>
          <Textarea title="Log excerpt" name="log" /><Submit busy={action.active}>Attach log</Submit></Form>}
      </div>}
    </>}
  </Modal>
}
