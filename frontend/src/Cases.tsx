import { ArrowDownToLine, Plus, Search } from 'lucide-react'
import { useState } from 'react'
import { api, canEdit, canReview, items, projectPath, versioned } from './api'
import type { Binding, CaseRevision, Group, ImportBatch, ImportRow, Project, Review, TestCase } from './api'
import { ActionNotice, Back, Badge, Card, Empty, Form, Heading, Input, JsonView, Loading, Modal, Notice, RowLink,
  Select, Submit, Table, Textarea, cleanLines, date, field, label, navigate, short, useAction, useLoad } from './ui'

const choices = (values: string[]) => values.map(value => ({ value, label: label(value) }))
const groupChoices = (groups: Group[]) => groups.map(group => ({ value: group.id, label: group.name }))

function CaseForm({ groups, revision, busy, onSubmit }: {
  groups: Group[]; revision?: CaseRevision; busy: boolean; onSubmit: (body: object) => void
}) {
  const [steps, setSteps] = useState(() => revision?.steps ?? [])
  return <Form onSubmit={form => onSubmit({
    ...(!revision && { key: field(form, 'key') }), feature_id: field(form, 'feature_id'), description: field(form, 'description'),
    preconditions: field(form, 'preconditions'), expected_result: field(form, 'expected_result'),
    priority: field(form, 'priority'), category: field(form, 'category'),
    steps: revision ? steps.map(step => ({
      instruction: field(form, `step-${step.position}`),
      expected_result: field(form, `outcome-${step.position}`) || null,
    })) : cleanLines(form.get('steps')).map(instruction => ({ instruction })),
  })}>
    {!revision && <Input name="key" title="Case ID" placeholder="CART-QTY-01" />}
    <Input name="description" title="Description" value={revision?.description} />
    <Select name="feature_id" title="Feature" options={groupChoices(groups)} value={revision?.feature_id} />
    <div className="form-row"><Select name="priority" title="Priority" value={revision?.priority ?? 'medium'}
      options={choices(['critical', 'high', 'medium', 'low'])} />
      <Select name="category" title="Category" value={revision?.category ?? 'positive'}
        options={choices(['positive', 'negative', 'boundary', 'edge', 'other'])} /></div>
    <Textarea name="preconditions" title="Preconditions" value={revision?.preconditions} required={false} />
    {revision ? <div className="case-steps">
      {steps.map((step, index) => <div className="form" key={step.position}>
        <Textarea name={`step-${step.position}`} title={`Step ${index + 1}`} value={step.instruction} rows={2} />
        <Textarea name={`outcome-${step.position}`} title={`Expected result for step ${index + 1}`}
          value={step.expected_result ?? ''} required={false} rows={2} />
        <button type="button" className="button text" disabled={steps.length === 1}
          onClick={() => setSteps(current => current.filter(row => row.position !== step.position))}>Remove step {index + 1}</button>
      </div>)}
      <button type="button" className="button secondary" disabled={steps.length >= 50}
        onClick={() => setSteps(current => [...current, {
          position: Math.max(...current.map(row => row.position)) + 1, instruction: '', expected_result: null,
        }])}>Add step</button>
    </div> : <Textarea name="steps" title="Steps (one per line)" />}
    <Textarea name="expected_result" title="Expected result" value={revision?.expected_result} />
    <Submit busy={busy}>{revision ? 'Save new revision' : 'Create test case'}</Submit>
  </Form>
}

function Imports({ scope, close }: { scope: string; close: () => void }) {
  const [batch, setBatch] = useState<ImportBatch>()
  const action = useAction()
  const preview = useLoad(batch ? `${scope}/import-batches/${batch.id}/rows` : '',
    () => items<ImportRow>(`${scope}/import-batches/${batch!.id}/rows`))
  return <Modal title="Import test cases" description="Upload a CSV or XLSX file and review each row before committing." onClose={close}>
    <ActionNotice action={action} />
    <Form onSubmit={form => action.run(async () => {
      setBatch(await api<ImportBatch>(`${scope}/import-batches`, { method: 'POST', body: form }))
    })}>
      <label className="field">Test case file<input type="file" name="file" accept=".csv,.xlsx" required /></label>
      <Submit busy={action.active}>Preview import</Submit>
    </Form>
    {batch && <div className="import-preview">
      <div className="detail-header"><strong>{batch.file_name}</strong><Badge value={batch.state} /></div>
      <p>{batch.row_count} rows · {batch.error_count} with errors</p><Notice text={preview.error} />
      {preview.loading && <Loading />}
      {preview.data && <Table headings={['Row', 'Case', 'Action', 'Errors']}>{preview.data.map(row => <tr key={row.row_number}>
        <td>{row.row_number}</td><td>{row.draft?.key ?? '—'}</td><td>{label(row.proposed_action)}</td>
        <td>{row.errors.map(error => `${error.field} (${label(error.code)})`).join(', ') || '—'}</td></tr>)}</Table>}
      {batch.state === 'valid' && <button className="button primary" disabled={action.active} onClick={() => action.run(async () => {
        await api(`${scope}/import-batches/${batch.id}/commit`, { method: 'POST', idempotent: true })
        setBatch({ ...batch, state: 'committed' })
      }, 'Import committed successfully.')}>Commit import</button>}
    </div>}
  </Modal>
}

export function Cases({ project, id }: { project: Project; id?: string }) {
  const scope = projectPath(project.id)
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [suite, setSuite] = useState('')
  const [archived, setArchived] = useState(false)
  const [dialog, setDialog] = useState(id === 'import' ? 'import' : '')
  const editor = canEdit(project.role)
  const action = useAction()
  const features = useLoad(scope, () => items<Group>(`${scope}/features`))
  const suites = useLoad(scope, () => items<Group>(`${scope}/suites`))
  const path = `${scope}/cases?${new URLSearchParams({
    archived: String(archived), ...(status && { review_state: status }), ...(suite && { suite_id: suite }),
  })}`
  const cases = useLoad(path, () => items<TestCase>(path))
  if (id && id !== 'import') return <CaseDetail project={project} id={id} features={features.data ?? []} suites={suites.data ?? []} />
  const shown = cases.data?.filter(item => `${item.key} ${item.description}`.toLowerCase().includes(query.toLowerCase()))
  function close() {
    setDialog(''); action.clear(); cases.refresh()
    if (id === 'import') navigate('cases')
  }
  return <>
    <Heading title="Test cases" description="Manage case revisions, features, suites, and imports."
      actions={editor && <>
        <button className="button secondary" onClick={() => setDialog('import')}><ArrowDownToLine size={16} />Import cases</button>
        <button className="button primary" onClick={() => setDialog('case')}><Plus size={16} />New case</button>
      </>} />
    <Notice text={cases.error || features.error || suites.error} />
    <Card title="Case library" aside={editor && <div className="actions">
      <button className="button text" onClick={() => setDialog('features')}>New feature</button>
      <button className="button text" onClick={() => setDialog('suites')}>New suite</button>
    </div>}>
      <div className="toolbar"><label className="search"><Search size={17} /><input aria-label="Search cases" placeholder="Search by case ID or description" value={query} onChange={e => setQuery(e.target.value)} /></label>
        <select aria-label="Filter by review status" value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">All review states</option>{choices(['draft','pending','approved','rejected']).map(v => <option key={v.value} value={v.value}>{v.label}</option>)}</select>
        <select aria-label="Filter by suite" value={suite} onChange={e => setSuite(e.target.value)}><option value="">All suites</option>
          {suites.data?.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        <select aria-label="Filter by archive state" value={String(archived)} onChange={event => setArchived(event.target.value === 'true')}>
          <option value="false">Active cases</option><option value="true">Archived cases</option>
        </select>
      </div>
      {cases.loading && <Loading />}
      {shown?.length ? <Table headings={['Test case', 'Feature', 'Priority', 'Review', '']}>
        {shown.map(item => <tr key={item.id}><td><a className="table-title" href={`#/cases/${item.id}`}>{item.description}</a><small>{item.key}</small></td>
          <td>{features.data?.find(group => group.id === item.feature_id)?.name ?? '—'}</td>
          <td><Badge value={item.priority} /></td><td><Badge value={item.review_state} /></td>
          <td><RowLink text="Open" path={`cases/${item.id}`} /></td></tr>)}
      </Table> : !cases.loading && <Empty title={query ? 'No matching cases' : 'No cases in this view'} />}
    </Card>
    {dialog === 'import' && editor && <Imports scope={scope} close={close} />}
    {dialog === 'case' && <Modal title="New test case" onClose={close}><ActionNotice action={action} />
      {features.data?.length ? <CaseForm groups={features.data} busy={action.active} onSubmit={body => action.run(async () => {
        const created = await api<TestCase>(`${scope}/cases`, { method:'POST', body })
        navigate(`cases/${created.id}`)
      })} /> : <Empty title="Create a feature first" action={<button className="button secondary" onClick={() => setDialog('features')}>New feature</button>} />}
    </Modal>}
    {(dialog === 'features' || dialog === 'suites') && <Modal title={dialog === 'features' ? 'New feature' : 'New suite'} onClose={close}>
      <ActionNotice action={action} /><Form onSubmit={form => action.run(async () => {
        await api(`${scope}/${dialog}`, { method:'POST', body:{ key: field(form,'key'), name: field(form,'name') } })
        features.refresh(); suites.refresh(); close()
      })}><Input name="key" title="Key" placeholder="CART" /><Input name="name" title="Name" /><Submit busy={action.active}>Save</Submit></Form>
    </Modal>}
  </>
}

const bindingSample = JSON.stringify({ schema_version: 1, steps: [
  { action: 'open_route', route: 'cart' },
  { action: 'assert_value', locator: { by: 'test_id', value: 'line-quantity' }, expected: '2' },
]}, null, 2)

function CaseDetail({ project, id, features, suites }: { project: Project; id: string; features: Group[]; suites: Group[] }) {
  const scope = projectPath(project.id)
  const path = `${scope}/cases/${id}`
  const [dialog, setDialog] = useState('')
  const action = useAction()
  const current = useLoad(path, () => versioned<TestCase>(path))
  const record = current.data?.data
  const versions = useLoad(record ? `${path}/revisions` : '', () => items<CaseRevision>(`${path}/revisions`))
  const latestId = record?.latest_revision_id
  const detail = useLoad(latestId ?? '', () => api<CaseRevision>(`${path}/revisions/${latestId}`))
  const bindings = useLoad(latestId ?? '', () => items<Binding>(`${path}/revisions/${latestId}/bindings`))
  const cites = useLoad(latestId ?? '', () => api<{items:{id:string; source_title:string; version:number; excerpt:string}[]}>
    (`${path}/revisions/${latestId}/citations`))
  const editor = canEdit(project.role)
  function toReview(target_type: string, target_id: string) {
    return action.run(async () => {
      const review = await api<Review>(`${scope}/reviews`, { method:'POST', body:{target_type,target_id} })
      navigate(`reviews/${review.id}`)
    })
  }
  if (current.loading) return <Loading />
  if (!record) return <Notice text={current.error || 'Case unavailable.'} />
  const revision = detail.data
  return <>
    <Back path="cases" text="Test cases" />
    <Heading title={record.description} description={`${record.key} · ${revision ? `Revision ${revision.revision_number}` : 'Latest revision'}`}
      actions={editor && !record.archived && <><button className="button secondary" onClick={() => setDialog('edit')}>Edit case</button>
        {record.review_state === 'draft' && !record.archived && <button className="button primary"
          disabled={action.active} onClick={() => toReview('case_revision', record.latest_revision_id)}>Request review</button>}</>} />
    <ActionNotice action={action} /><Notice text={detail.error || bindings.error || cites.error} />
    <div className="two-column">
      <Card title="Case details" aside={<Badge value={record.review_state} />}>
        {revision && <div className="card-body prose"><h3>Preconditions</h3><p>{revision.preconditions || 'None recorded'}</p>
          <h3>Test steps</h3><ol>{revision.steps.map(step => <li key={step.position}>
            {step.instruction}{step.expected_result && <div className="muted">Expected · {step.expected_result}</div>}
          </li>)}</ol>
          <h3>Expected result</h3><p>{revision.expected_result}</p>
          {revision.source_quote && <blockquote>{revision.source_quote}</blockquote>}
          {cites.data?.items.map(source => <blockquote key={source.id}>{source.excerpt}<cite>{source.source_title} · v{source.version}</cite></blockquote>)}
        </div>}
      </Card>
      <Card title="Revision history"><div className="card-body">
        {versions.data?.map(row => <div className="detail-line" key={row.id}><span>Revision {row.revision_number}<small>{label(row.origin)}</small></span>
          <Badge value={row.id === record.approved_revision_id ? 'approved' : row.id === latestId ? record.review_state : 'archived'} /></div>)}
        {editor && <button className="button secondary" onClick={() => setDialog('suite')}>Assign to suite</button>}
        {editor && <button className="button text" onClick={() => action.run(async () => {
          await api(path,{method:'PATCH',version:current.data?.etag,body:{archived:!record.archived}})
          current.refresh()
        }, 'Case updated.')}>{record.archived ? 'Restore case' : 'Archive case'}</button>}
      </div></Card>
    </div>
    <Card title="Automation bindings" description="Browser actions require their own review."
      aside={editor && !record.archived && <button className="button secondary" onClick={() => setDialog('binding')}>New binding</button>}>
      {bindings.data?.length ? <Table headings={['Version','Steps','Review','']}>{bindings.data.map(binding => <tr key={binding.id}>
        <td>Binding {binding.binding_version}</td><td>{binding.steps.length}</td><td><Badge value={binding.review_state} /></td>
        <td>{editor && binding.review_state === 'draft' && <button className="button text" onClick={() => toReview('automation_binding',binding.id)}>Request review</button>}</td>
      </tr>)}</Table> : <Empty title="No automation bindings for this revision" />}
    </Card>
    {dialog === 'edit' && revision && <Modal title="New case revision" onClose={() => setDialog('')}>
      <ActionNotice action={action} /><CaseForm revision={revision} groups={features} busy={action.active} onSubmit={body => action.run(async () => {
        await api(`${path}/revisions`, { method:'POST', body, version:current.data?.etag })
        setDialog(''); current.refresh(); versions.refresh()
      })} /></Modal>}
    {dialog === 'binding' && <Modal title="New automation binding" onClose={() => setDialog('')}>
      <ActionNotice action={action} /><Form onSubmit={form => action.run(async () => {
        await api(`${path}/revisions/${latestId}/bindings`, {method:'POST',body:JSON.parse(field(form,'spec')) as object})
        setDialog(''); bindings.refresh()
      })}><Textarea name="spec" title="Typed browser steps (JSON)" rows={11} value={bindingSample}/>
        <Submit busy={action.active}>Save binding</Submit></Form></Modal>}
    {dialog === 'suite' && <Modal title="Assign case to a suite" onClose={() => setDialog('')}>
      <ActionNotice action={action} /><Form onSubmit={form => action.run(async () => {
        await api(`${scope}/suites/${field(form,'suite')}/cases/${id}`, {method:'PUT'})
        setDialog('')
      }, 'Suite assignment saved.')}><Select name="suite" title="Suite" options={groupChoices(suites)} />
        <Submit busy={action.active}>Assign case</Submit></Form></Modal>}
  </>
}

export function Reviews({ project, id }: {project: Project; id?: string}) {
  const scope = projectPath(project.id)
  const [state, setState] = useState('pending')
  const path = `${scope}/reviews${state ? `?state=${state}` : ''}`
  const collection = useLoad(id ? '' : path, () => items<Review>(path))
  const detail = useLoad(id ? `${scope}/reviews/${id}` : '', () => versioned<Review>(`${scope}/reviews/${id}`))
  const target = useLoad(id ? `${scope}/reviews/${id}/target` : '', () => api<Record<string,unknown>>(`${scope}/reviews/${id}/target`))
  const action = useAction()
  if (id) {
    const review = detail.data?.data
    return <><Back path="reviews" text="Review queue" /><Heading title={review ? label(review.target_type) + ' review' : 'Review'}
      description="Inspect the exact revision before recording your decision." />
      <Notice text={detail.error || target.error} /><ActionNotice action={action} />
      {(detail.loading || target.loading) && <Loading />}
      {review && target.data && <div className="two-column"><Card title="Revision under review" aside={<Badge value={review.state} />}>
        <div className="card-body">
          {review.target_type === 'case_revision' ? <div className="prose"><h3>{String(target.data.description)}</h3>
            <p>{String(target.data.preconditions || 'No preconditions')}</p><ol>{(target.data.steps as CaseRevision['steps']).map(step => <li key={step.position}>{step.instruction}</li>)}</ol>
            <h3>Expected result</h3><p>{String(target.data.expected_result)}</p>
            {typeof target.data.source_quote === 'string' && <blockquote>{target.data.source_quote}</blockquote>}
          </div> : <JsonView data={target.data} />}
        </div></Card><Card title="Decision"><div className="card-body">
          {review.state === 'pending' && canReview(project.role)
            ? <Form onSubmit={form => action.run(async () => {
              await api(`${scope}/reviews/${review.id}`, { method:'PATCH',version:detail.data?.etag,
                body:{decision:field(form,'decision'),rationale:field(form,'rationale') || null} })
              detail.refresh()
            }, 'Review decision saved.')}>
              <Select title="Decision" name="decision" options={choices(['approve','reject'])} />
              <Textarea name="rationale" title="Rationale" required={false} /><Submit busy={action.active}>Record decision</Submit>
            </Form> : <Empty title={review.state === 'pending' ? 'Reviewer permission required' : label(review.state)}
              text={review.rationale ?? undefined} />}
        </div></Card></div>}
    </>
  }
  return <><Heading title="Review queue" description="Approve or reject exact case, automation, and Jira draft revisions." />
    <Notice text={collection.error} /><Card title="Review requests" aside={<select aria-label="Review state" value={state} onChange={e => setState(e.target.value)}>
      <option value="">All requests</option>{choices(['pending','approved','rejected']).map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
    </select>}>
      {collection.loading && <Loading />}
      {collection.data?.length ? <Table headings={['Revision','Type','State','Decision date','']}>{collection.data.map(row => <tr key={row.id}>
        <td><strong>{short(row.target_id)}</strong></td><td>{label(row.target_type)}</td><td><Badge value={row.state} /></td>
        <td>{date(row.decided_at)}</td><td><RowLink text="Review" path={`reviews/${row.id}`} /></td></tr>)}
      </Table> : !collection.loading && <Empty title="No reviews in this view" />}
    </Card></>
}
