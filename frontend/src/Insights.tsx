import { Download, Plus, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, canEdit, canReview, download, items, projectPath, versioned } from './api'
import type { Export, JiraDraft, Project, Report, Review, Source, Submission } from './api'
import { ActionNotice, Back, Badge, Card, Empty, Form, Heading, Input, JsonView, Loading, Modal, Notice, RowLink,
  Submit, Table, Textarea, cleanLines, date, field, label, navigate, percent, short, useAction, useLoad } from './ui'

export function Reports({project,id}:{project:Project;id?:string}) {
  const scope = projectPath(project.id)
  if (id) return <ReportDetail scope={scope} id={id} reviewer={canReview(project.role)} />
  return <ReportList scope={scope} />
}

function ReportList({scope}:{scope:string}) {
  const reports = useLoad(scope,()=>items<Report>(`${scope}/reports`))
  return <><Heading title="Reports" description="Review execution summaries and export ready snapshots." />
    <Notice text={reports.error}/><Card title="Execution reports" aside={<button className="icon-button" onClick={reports.refresh} aria-label="Refresh reports"><RefreshCw size={16}/></button>}>
      {reports.loading ? <Loading /> : reports.data?.length ? <Table headings={['Run','Version','Status','Generated','']}>
        {[...reports.data].sort((a,b)=>(b.snapshot?.generated_at??'').localeCompare(a.snapshot?.generated_at??'')).map(row=><tr key={row.id}>
          <td><strong>Run {short(row.run_id)}</strong></td><td>v{row.version}</td><td><Badge value={row.state}/></td>
          <td>{date(row.snapshot?.generated_at??null)}</td><td><RowLink text="Open" path={`reports/${row.id}`}/></td></tr>)}
      </Table> : <Empty title="No reports yet" action={<a className="button secondary" href="#/runs">Open test runs</a>}/>}
    </Card></>
}

function ReportDetail({scope,id,reviewer}:{scope:string;id:string;reviewer:boolean}) {
  const path = `${scope}/reports/${id}`
  const data = useLoad(path,()=>Promise.all([api<Report>(path),items<Export>(`${path}/exports`)]))
  const action=useAction()
  const report = data.data?.[0], exports = data.data?.[1] ?? []
  const busy = report?.state === 'queued' || exports.some(row=>row.state==='queued')
  useEffect(()=>{
    if (!busy) return
    const timer=setInterval(data.refresh,2500)
    return ()=>clearInterval(timer)
  },[busy])
  const summary=report?.snapshot?.summary
  return <><Back path="reports" text="Reports" />
    <Heading title={`Execution report${report?` v${report.version}`:''}`} description={report ? `Run ${short(report.run_id)} · ${date(report.snapshot?.generated_at??null)}` : undefined}
      actions={<>{report && <Badge value={report.state}/>}<button className="button secondary" onClick={data.refresh}><RefreshCw size={16}/>Refresh</button></>} />
    <Notice text={data.error || (report?.error_code ? label(report.error_code) : undefined)}/><ActionNotice action={action}/>
    {data.loading && <Loading />}
    {summary && <><div className="metrics compact">{[['Pass rate',percent(summary.pass_rate)],['Failure rate',percent(summary.failure_rate)],
      ['Requirement coverage',percent(summary.required_coverage)],['Exercised coverage',percent(summary.exercised_coverage)]].map(([name,value])=>
      <div className="metric" key={name}><span>{name}</span><strong>{value}</strong></div>)}</div>
      <Card title="Recorded outcomes"><div className="card-body outcome-grid">{Object.entries(summary.counts).map(([state,count])=>
        <div key={state}><Badge value={state}/><strong>{count}</strong></div>)}</div></Card>
      <Card title="Recommended actions" aside={<RowLink text="Inspect run" path={`runs/${report!.run_id}`} />}>
        {report?.snapshot?.recommendations.length ? <ul className="card-body recommendations">{report.snapshot.recommendations.map((row,index)=>
          <li key={`${row.case_key}-${index}`}><strong>{row.case_key}</strong> {row.action}</li>)}</ul> : <Empty title="No follow-up actions were recorded" />}
      </Card>
    </>}
    {report && <Card title="Exports" aside={reviewer && report.state==='ready' && <div className="actions">{['html','pdf'].map(format=>
      <button key={format} className="button secondary" disabled={action.active || exports.some(row=>row.format===format && row.state!=='failed')}
        onClick={()=>action.run(async()=>{await api(`${path}/exports`,{method:'POST',idempotent:true,body:{format}});data.refresh()},'Export queued.')}>
        Export {format.toUpperCase()}</button>)}</div>}>
      {exports.length ? <Table headings={['Format','Status','']}>{exports.map(row=><tr key={row.id}><td>{row.format.toUpperCase()}</td>
        <td><Badge value={row.state}/>{row.error_code && <small>{label(row.error_code)}</small>}</td><td>{row.state==='ready' && <button className="button text"
          onClick={()=>action.run(()=>download(row.content_url,`qa-report-${short(id)}.${row.format}`))}><Download size={15}/>Download {row.format.toUpperCase()}</button>}</td></tr>)}</Table>
        : <Empty title="No exports for this report" />}
    </Card>}
  </>
}

const sourceKinds=['document','requirement','test_case','report']
export function Knowledge({project}:{project:Project}) {
  const scope=projectPath(project.id)
  const sources=useLoad(scope,()=>items<Source>(`${scope}/knowledge-sources`))
  const [editing,setEditing]=useState<Source | null | false>(false)
  const [kind,setKind]=useState('document')
  const action=useAction(), admin=project.role==='project_admin'
  const queued=sources.data?.some(row=>row.revisions[0]?.state==='queued')
  useEffect(()=>{
    if (!queued) return
    const timer=setInterval(sources.refresh,2500)
    return ()=>clearInterval(timer)
  },[queued])
  function open(source:Source|null){
    setKind(source?.kind??'document');setEditing(source);action.clear()
  }
  return <><Heading title="Knowledge base" description="Manage the project sources available to generation and failure analysis."
    actions={admin && <button className="button primary" onClick={()=>open(null)}><Plus size={16}/>New source</button>}/>
    <Notice text={sources.error}/><ActionNotice action={action}/>
    <Card title="Indexed sources" aside={<button className="icon-button" onClick={sources.refresh} aria-label="Refresh sources"><RefreshCw size={16}/></button>}>
      {sources.loading ? <Loading /> : sources.data?.length ? <Table headings={['Source','Kind','Active version','Status','']}>
        {sources.data.map(row=><tr key={row.id}><td><strong>{row.title}</strong><small>{row.revisions[0]?.error_code ? label(row.revisions[0].error_code) : ''}</small></td>
          <td>{label(row.kind)}</td><td>{row.active_version ? `v${row.active_version}` : '—'}</td>
          <td><Badge value={row.retired?'retired':row.revisions[0]?.state??'queued'}/></td>
          <td>{admin && !row.retired && <div className="actions"><button className="button text" onClick={()=>open(row)}>New revision</button>
            <button className="button text" onClick={()=>action.run(async()=>{
              await api(`${scope}/knowledge-sources/${row.id}/retire`,{method:'POST'});sources.refresh()
            },'Source retired.')}>Retire</button></div>}</td></tr>)}
      </Table> : <Empty title="No sources indexed" text="A project administrator can add documentation or reference an approved project record."/>}
    </Card>
    {editing!==false && <Modal title={editing?'New source revision':'New knowledge source'} onClose={()=>{setEditing(false);action.clear()}}>
      <ActionNotice action={action}/><Form onSubmit={form=>action.run(async()=>{
        const body={...(!editing && {title:field(form,'title'),kind}),
          ...(kind==='document' ? {content:field(form,'document')} : {reference_id:field(form,'reference')})}
        await api(`${scope}/knowledge-sources${editing?`/${editing.id}/revisions`:''}`,{method:'POST',body})
        setEditing(false);sources.refresh()
      },'Indexing queued.')}>
        {!editing && <><Input title="Source title" name="title"/><label className="field">Source kind<select value={kind} onChange={e=>setKind(e.target.value)}>
          {sourceKinds.map(item=><option value={item} key={item}>{label(item)}</option>)}</select></label></>}
        {kind==='document' ? <Textarea title="Document text or Markdown" name="document" rows={8}/> :
          <Input title={kind==='report'?'Report ID':'Approved resource revision ID'} name="reference"/>}
        <Submit busy={action.active}>Queue indexing</Submit>
      </Form>
    </Modal>}
  </>
}

type Mapping={site:string; project_key:string; issue_type_id:string}
type DraftRevision={id:string;version:number;destination:Mapping;fields:Record<string,unknown>;payload_sha256:string}

export function JiraPage({project,id}:{project:Project;id?:string}) {
  const scope=projectPath(project.id)
  if (id?.startsWith('new-')) return <DraftForm scope={scope} attempt={id.slice(4)} editor={canEdit(project.role)} />
  if (id) return <DraftDetail scope={scope} id={id} project={project}/>
  return <JiraList scope={scope} project={project}/>
}

function JiraList({scope,project}:{scope:string;project:Project}) {
  const drafts=useLoad(scope,()=>items<JiraDraft>(`${scope}/jira-drafts`))
  const [mode,setMode]=useState('')
  const [mapping,setMapping]=useState<{data:Mapping;etag:string|null}|null>(null)
  const [issue,setIssue]=useState<{key:string;summary:string;status:string|null;url:string}>()
  const action=useAction()
  return <><Heading title="Jira" description="Prepare and review bug drafts linked to recorded test attempts."
    actions={<>{project.role==='project_admin' && <button className="button secondary" onClick={()=>action.run(async()=>{
      setMode('config');setMapping(null)
      try { setMapping(await versioned<Mapping>(`${scope}/jira-connection`)) } catch { setMapping(null) }
    })}>Configure Jira</button>}<button className="button secondary" onClick={()=>{setMode('lookup');action.clear()}}>Find Jira issue</button>
    {canEdit(project.role) && <button className="button primary" onClick={()=>navigate('jira/new-')}><Plus size={16}/>New draft</button>}</>}/>
    <Notice text={drafts.error}/><ActionNotice action={action}/>
    <Card title="Bug drafts">{drafts.loading ? <Loading /> : drafts.data?.length ? <Table headings={['Draft','Observed attempt','']}>
      {drafts.data.map(row=><tr key={row.id}><td><strong>{row.summary}</strong></td><td>{short(row.attempt_id)}</td>
        <td><RowLink text="Open" path={`jira/${row.id}`}/></td></tr>)}</Table> :
      <Empty title="No Jira drafts" text="Open a failed run to draft a bug from its observed attempt." />}</Card>
    {mode==='config' && <Modal title="Configure Jira project mapping" onClose={()=>{setMode('');action.clear()}}>
      <ActionNotice action={action}/><Form key={mapping?.etag??'new'} onSubmit={form=>action.run(async()=>{
        await api(`${scope}/jira-connection`,{method:'PUT',version:mapping?.etag,body:{
          site:field(form,'site'),project_key:field(form,'key'),issue_type_id:field(form,'type'),
        }})
        setMode('')
      },'Jira mapping saved.')}>
        <Input title="Approved Jira site slug" name="site" value={mapping?.data.site}/>
        <Input title="Jira project key" name="key" value={mapping?.data.project_key}/>
        <Input title="Jira issue type ID" name="type" value={mapping?.data.issue_type_id}/>
        <Submit busy={action.active}>Save mapping</Submit>
      </Form>
    </Modal>}
    {mode==='lookup' && <Modal title="Find Jira issue" onClose={()=>{setMode('');action.clear();setIssue(undefined)}}>
      <ActionNotice action={action}/><Form onSubmit={form=>action.run(async()=>{
        setIssue(await api(`${scope}/jira/issues/${encodeURIComponent(field(form,'key'))}`))
      })}><Input title="Jira issue key" name="key" placeholder="QA-123"/><Submit busy={action.active}>Find issue</Submit></Form>
      {issue && <p><a className="text-link" href={issue.url} target="_blank" rel="noreferrer">{issue.key} · {issue.summary}</a>{issue.status && <Badge value={issue.status}/>}</p>}
    </Modal>}
  </>
}

function DraftForm({scope,attempt,editor}:{scope:string;attempt:string;editor:boolean}) {
  const action=useAction()
  return <><Back path="jira" text="Jira drafts" /><Heading title="New Jira draft" description="Record the expected and observed behavior before asking for a review."/>
    <Card title="Bug details"><div className="card-body"><ActionNotice action={action}/>
      {editor ? <Form onSubmit={form=>action.run(async()=>{
        const draft=await api<JiraDraft>(`${scope}/jira-drafts`,{method:'POST',body:{
          attempt_id:field(form,'attempt'),summary:field(form,'summary'),expected_result:field(form,'expected'),
          observed_result:field(form,'observed'),reproduction_steps:cleanLines(form.get('steps')),
        }})
        navigate(`jira/${draft.id}`)
      })}>
        <Input title="Failed attempt ID" name="attempt" value={attempt}/><Input title="Summary" name="summary"/>
        <Textarea title="Expected result" name="expected"/><Textarea title="Observed result" name="observed"/>
        <Textarea title="Reproduction steps (one per line)" name="steps"/><Submit busy={action.active}>Save draft</Submit>
      </Form> : <Empty title="Author permission required" />}
    </div></Card></>
}

function DraftDetail({scope,id,project}:{scope:string;id:string;project:Project}) {
  const path=`${scope}/jira-drafts/${id}`
  const draft=useLoad(path,()=>versioned<JiraDraft>(path))
  const revisionId=draft.data?.data.latest_revision_id
  const [edit,setEdit]=useState(false)
  const action=useAction()
  const versionPath=revisionId?`${path}/revisions/${revisionId}`:''
  const record=useLoad(versionPath,()=>Promise.all([
    api<DraftRevision>(versionPath),items<Review>(`${scope}/reviews`),api<Submission|null>(`${versionPath}/submission`),
  ]))
  const submission=record.data?.[2]
  const review=record.data?.[1].find(row=>row.target_type==='jira_draft_revision' && row.target_id===revisionId)
  const revision=record.data?.[0]
  const busy=submission?.state==='queued'||submission?.state==='submitting'
  useEffect(()=>{
    if (!busy) return
    const timer=setInterval(record.refresh,2500)
    return ()=>clearInterval(timer)
  },[busy])
  return <><Back path="jira" text="Jira drafts" />
    <Heading title={draft.data?.data.summary??'Jira draft'} description={revision?`Draft revision ${revision.version}`:undefined}
      actions={canEdit(project.role) && !submission && <button className="button secondary" onClick={()=>setEdit(true)}>New revision</button>}/>
    <Notice text={draft.error||record.error}/><ActionNotice action={action}/>
    {(draft.loading||record.loading) && <Loading />}
    {revision && <div className="two-column"><Card title="Payload under review" description={`${revision.destination.site} · ${revision.destination.project_key}`}>
      <div className="card-body"><JsonView data={revision.fields}/></div>
    </Card><Card title="Approval and submission"><div className="card-body"><div className="stack">
      {review ? <><Badge value={review.state}/><a className="text-link" href={`#/reviews/${review.id}`}>Inspect review</a></> :
        canEdit(project.role) && <button className="button secondary" onClick={()=>action.run(async()=>{
          const created = await api<Review>(`${scope}/reviews`,{method:'POST',body:{target_type:'jira_draft_revision',target_id:revisionId}})
          navigate(`reviews/${created.id}`)
        })}>Request review</button>}
      {review?.state==='approved' && !submission && canReview(project.role) && <button className="button primary"
        disabled={action.active} onClick={()=>action.run(async()=>{
          await api(`${versionPath}/submission`,{method:'POST',idempotent:true});record.refresh()
        },'Approved draft queued.')}>Submit approved bug</button>}
      {submission && <><Badge value={submission.state}/>{submission.issue_url && <a className="text-link" target="_blank" rel="noreferrer" href={submission.issue_url}>{submission.issue_key}</a>}
        {submission.error_code && <p className="muted">{label(submission.error_code)}</p>}
        {submission.state==='outcome_unknown' && canReview(project.role) && <button className="button secondary" onClick={()=>action.run(async()=>{
          await api(`${scope}/jira-submissions/${submission.id}/reconcile`,{method:'POST'});record.refresh()
        })}>Reconcile Jira submission</button>}
        {submission.state==='failed' && canEdit(project.role) && <button className="button secondary" onClick={()=>setEdit(true)}>New revision</button>}
      </>}
    </div></div></Card></div>}
    {edit && <Modal title="New Jira draft revision" onClose={()=>{setEdit(false);action.clear()}}>
      <ActionNotice action={action}/><Form onSubmit={form=>action.run(async()=>{
        await api(`${path}/revisions`,{method:'POST',version:draft.data?.etag,body:{
          summary:field(form,'summary'),expected_result:field(form,'expected'),observed_result:field(form,'observed'),
          reproduction_steps:cleanLines(form.get('steps')),
        }})
        setEdit(false);draft.refresh()
      })}><Input title="Summary" name="summary" value={draft.data?.data.summary}/><Textarea title="Expected result" name="expected"/>
        <Textarea title="Observed result" name="observed"/><Textarea title="Reproduction steps (one per line)" name="steps"/>
        <Submit busy={action.active}>Save draft revision</Submit></Form>
    </Modal>}
  </>
}
