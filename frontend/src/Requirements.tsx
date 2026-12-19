import { Plus, RefreshCw, Sparkles } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, canEdit, items, projectPath, versioned } from './api'
import type { Group, Project, Requirement, RequirementRevision, Workflow } from './api'
import { ActionNotice, Back, Badge, Card, Empty, Form, Heading, Input, Loading, Modal, Notice, RowLink,
  Select, Submit, Table, Textarea, cleanLines, field, label, navigate, short, useAction, useLoad } from './ui'

function requirementBody(form: FormData) {
  const criteria = cleanLines(form.get('criteria')).map(line => {
    const divider = line.indexOf('|')
    if (divider < 1) throw new Error('Use KEY | description for each acceptance criterion.')
    return { key: line.slice(0, divider).trim(), description: line.slice(divider + 1).trim() }
  })
  return { title: field(form, 'title'), text: field(form, 'text'), acceptance_criteria: criteria }
}

function RequirementFields({ revision, editing, busy, submit }: {
  revision?: RequirementRevision; editing: boolean; busy: boolean; submit: (form: FormData) => void
}) {
  return <Form onSubmit={submit}>
    {!editing && <Input name="key" title="Requirement key" placeholder="REQ-CART" />}
    <Input name="title" title="Title" value={revision?.title} />
    <Textarea name="text" title="Requirement" rows={5} value={revision?.text} />
    <Textarea name="criteria" title="Acceptance criteria (KEY | description)" required={false}
      value={revision?.acceptance_criteria.map(row => `${row.key} | ${row.description}`).join('\n')} />
    <Submit busy={busy}>{editing ? 'Save new revision' : 'Create requirement'}</Submit>
  </Form>
}

export function Requirements({ project, id }: { project: Project; id?: string }) {
  const scope = projectPath(project.id)
  if (id?.startsWith('workflow-')) return <WorkflowDetail scope={scope} id={id.slice(9)} editor={canEdit(project.role)} />
  if (id) return <RequirementDetail scope={scope} id={id} editor={canEdit(project.role)} />
  return <RequirementList scope={scope} editor={canEdit(project.role)} />
}

function RequirementList({ scope, editor }: { scope: string; editor: boolean }) {
  const [open, setOpen] = useState(false)
  const action = useAction()
  const req = useLoad(scope, () => items<Requirement>(`${scope}/requirements`))
  const workflows = useLoad(scope, () => items<Workflow>(`${scope}/workflows`))
  return <>
    <Heading title="Requirements" description="Version business rules and generate reviewable test cases."
      actions={editor && <button className="button primary" onClick={() => setOpen(true)}><Plus size={16} />New requirement</button>} />
    <Notice text={req.error || workflows.error} />
    <Card title="Requirement library">
      {req.loading ? <Loading /> : req.data?.length ? <Table headings={['Requirement', 'Key', '']}>
        {req.data.map(row => <tr key={row.id}><td><strong>{row.title}</strong></td><td><code>{row.key}</code></td>
          <td><RowLink text="Open" path={`requirements/${row.id}`} /></td></tr>)}
      </Table> : <Empty title="No requirements yet" />}
    </Card>
    <Card title="Generation workflows" aside={<button className="icon-button" onClick={workflows.refresh} aria-label="Refresh workflows"><RefreshCw size={16} /></button>}>
      {workflows.loading ? <Loading /> : workflows.data?.length ? <Table headings={['Requirement', 'State', 'Drafts', '']}>
        {workflows.data.map(row => <tr key={row.id}>
          <td>{req.data?.find(item => item.id === row.requirement_id)?.title ?? short(row.requirement_id)}</td>
          <td><Badge value={row.state} /></td><td>{row.drafts.length}</td>
          <td><RowLink text="Open workflow" path={`requirements/workflow-${row.id}`} /></td>
        </tr>)}
      </Table> : <Empty title="No generation workflows yet" />}
    </Card>
    {open && <Modal title="New requirement" onClose={() => { setOpen(false); action.clear() }}>
      <ActionNotice action={action} /><RequirementFields editing={false} busy={action.active} submit={form => action.run(async () => {
        const created = await api<Requirement>(`${scope}/requirements`, {
          method: 'POST', body: { key: field(form, 'key'), ...requirementBody(form) },
        })
        navigate(`requirements/${created.id}`)
      })} />
    </Modal>}
  </>
}

function RequirementDetail({ scope, id, editor }: { scope: string; id: string; editor: boolean }) {
  const path = `${scope}/requirements/${id}`
  const entry = useLoad(path, () => versioned<Requirement>(path))
  const current = entry.data?.data
  const version = current?.latest_revision_id
  const revision = useLoad(version ?? '', () => api<RequirementRevision>(`${path}/revisions/${version}`))
  const groups = useLoad(editor ? scope : '', () => Promise.all([
    items<Group>(`${scope}/features`), items<Group>(`${scope}/suites`),
  ]))
  const action = useAction()
  const [dialog, setDialog] = useState('')
  if (entry.loading) return <Loading />
  if (!current) return <Notice text={entry.error || 'Requirement unavailable.'} />
  const record = revision.data
  return <>
    <Back path="requirements" text="Requirements" />
    <Heading title={current.title} description={`${current.key}${record ? ` · Revision ${record.revision_number}` : ''}`}
      actions={editor && <><button className="button secondary" onClick={() => setDialog('revision')} disabled={!record}>New revision</button>
        <button className="button primary" onClick={() => setDialog('generate')} disabled={!record}><Sparkles size={16} />Generate cases</button></>} />
    <Notice text={revision.error || groups.error} />
    {revision.loading && <Loading />}
    {record && <Card title="Current requirement"><div className="card-body prose">
      <p className="pre-wrap">{record.text}</p><h3>Acceptance criteria</h3>
      {record.acceptance_criteria.length ? <ul>{record.acceptance_criteria.map(row =>
        <li key={row.id}><strong>{row.key}</strong> {row.description}</li>)}</ul> : <p>No baselined criteria.</p>}
    </div></Card>}
    {dialog === 'revision' && record && <Modal title="New requirement revision" onClose={() => { setDialog(''); action.clear() }}>
      <ActionNotice action={action} /><RequirementFields revision={record} editing busy={action.active} submit={form => action.run(async () => {
        await api(`${path}/revisions`, {method:'POST', version:entry.data?.etag, body:requirementBody(form)})
        setDialog(''); entry.refresh()
      })} />
    </Modal>}
    {dialog === 'generate' && <Modal title="Generate test cases" description="Generated drafts enter the human review queue." onClose={() => { setDialog(''); action.clear() }}>
      <ActionNotice action={action} />
      {groups.data?.[0].length ? <Form onSubmit={form => action.run(async () => {
        const result = await api<{id:string}>(`${scope}/generations`, { method:'POST', idempotent:true,
          body:{requirement_revision_id:version, feature_id:field(form,'feature'), suite_id:field(form,'suite') || null} })
        navigate(`requirements/workflow-${result.id}`)
      })}>
        <Select title="Feature" name="feature" options={groups.data[0].map(row => ({value:row.id,label:row.name}))} />
        <Select title="Suite" name="suite" optional options={groups.data[1].map(row => ({value:row.id,label:row.name}))} />
        <Submit busy={action.active}>Queue generation</Submit>
      </Form> : <Empty title="Create a feature in Test cases first" action={<a className="button secondary" href="#/cases">Open test cases</a>} />}
    </Modal>}
  </>
}

function WorkflowDetail({scope,id,editor}: {scope:string;id:string;editor:boolean}) {
  const path = `${scope}/workflows/${id}`
  const current = useLoad(path, () => api<Workflow>(path))
  const action = useAction()
  const workflow = current.data
  const busy = workflow?.state === 'queued' || workflow?.state === 'running'
  useEffect(() => {
    if (!busy) return
    const timer = setInterval(current.refresh, 2500)
    return () => clearInterval(timer)
  }, [busy])
  const source = useLoad(workflow?.requirement_id ?? '', () =>
    api<Requirement>(`${scope}/requirements/${workflow!.requirement_id}`))
  const analysis = workflow?.analyses.at(-1)
  async function resume(cancel = false) {
    if (!workflow?.pause_id) return
    await action.run(async () => {
      await api(`${path}/decisions`, {method:'POST',body:{
        pause_id:workflow.pause_id, decision:cancel ? 'cancel' : 'continue',
        clarified_requirement_revision_id:cancel ? null : source.data?.latest_revision_id,
      }})
      current.refresh()
    }, cancel ? 'Workflow cancelled.' : 'Updated revision queued.')
  }
  return <>
    <Back path="requirements" text="Requirements" />
    <Heading title="Generation workflow" description={source.data?.title} actions={<button className="button secondary" onClick={current.refresh}><RefreshCw size={16} />Refresh</button>} />
    <Notice text={current.error || source.error || (workflow?.error_code ? label(workflow.error_code) : undefined)} />
    <ActionNotice action={action} />
    {current.loading && <Loading />}
    {workflow && <>
      <Card title="Workflow state" aside={<Badge value={workflow.state} />}><div className="card-body prose">
        {analysis?.questions.map((question, i) => <div className="question" key={`${i}-${question.question}`}>
          <strong>{question.question}</strong>{question.blocking && <Badge value="awaiting_clarification" />}
          <blockquote>{question.source_quote}</blockquote>
        </div>)}
        {analysis?.citations.map(cite => <blockquote key={cite.id}>{cite.excerpt}<cite>{cite.source_title} · v{cite.version} · {cite.anchor}</cite></blockquote>)}
        {workflow.state === 'awaiting_clarification' && editor && <div className="actions">
          <a className="button secondary" href={`#/requirements/${workflow.requirement_id}`}>Edit requirement</a>
          <button className="button primary" disabled={!source.data || source.data.latest_revision_id === workflow.requirement_revision_id || action.active}
            onClick={() => resume()}>Resume with latest revision</button>
          <button className="button text" disabled={action.active} onClick={() => resume(true)}>Cancel workflow</button>
        </div>}
      </div></Card>
      <Card title="Generated drafts">
        {workflow.drafts.length ? <Table headings={['Revision', 'State', '']}>{workflow.drafts.map(draft => <tr key={draft.case_revision_id}>
          <td><a className="table-title" href={`#/cases/${draft.case_id}`}>{short(draft.case_revision_id)}</a></td>
          <td><Badge value={draft.review_state} /></td>
          <td>{draft.review_id && <RowLink text="Inspect review" path={`reviews/${draft.review_id}`} />}</td>
        </tr>)}</Table> : <Empty title="No drafts for this workflow" />}
      </Card>
    </>}
  </>
}
