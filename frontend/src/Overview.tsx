import { ArrowDownToLine, ArrowRight, CheckCircle2, ClipboardList, FileCheck2, Play, Activity, RefreshCw } from 'lucide-react'
import { api, canEdit, canReview, projectPath } from './api'
import type { Dashboard, Project, Run } from './api'
import { Badge, Card, Empty, Heading, Loading, Notice, RowLink, Table, date, percent, short, useLoad } from './ui'

const recorded = (run: Run) => (run.counts.passed ?? 0) + (run.counts.failed ?? 0)
const passRate = (run: Run | undefined) => run && recorded(run) ? (run.counts.passed ?? 0) / recorded(run) : null
const count = (run: Run, status: string) => run.counts[status] ?? 0

export function Overview({ project }: { project: Project }) {
  const scope = projectPath(project.id)
  const { data, error, loading, refresh } = useLoad(scope, () => api<Dashboard>(`${scope}/dashboard`))
  const latest = data?.recent_runs.find(run => run.finished_at)
  const runsWithResults = [...(data?.recent_runs ?? [])].reverse().filter(run => Object.values(run.counts).some(Boolean))
  const ceiling = Math.max(1, ...runsWithResults.map(run => Object.values(run.counts).reduce((a, b) => a + b, 0)))
  const metrics = [
    { name: 'Test cases', value: data?.active_cases, detail: data && `${data.approved_cases} approved`, icon: ClipboardList, tone: 'blue', route: 'cases' },
    { name: 'Latest pass rate', value: percent(passRate(latest)), detail: latest ? `Run ${short(latest.id)}` : 'No finished run yet', icon: CheckCircle2, tone: 'green', route: latest ? `runs/${latest.id}` : 'runs' },
    { name: 'Pending reviews', value: data?.pending_reviews, detail: 'Awaiting a decision', icon: FileCheck2, tone: 'amber', route: 'reviews' },
    { name: 'Test runs', value: data?.run_total, detail: 'Across this project', icon: Activity, tone: 'violet', route: 'runs' },
  ]
  return <>
    <Heading title="QA overview" description={`Track test coverage and execution outcomes for ${project.name}.`}
      actions={<>{canEdit(project.role) && <a className="button secondary" href="#/cases/import"><ArrowDownToLine size={16} />Import cases</a>}
        {canReview(project.role) && <a className="button primary" href="#/runs/new"><Play size={15} />New run</a>}</>} />
    <Notice text={error} />
    {loading && <Loading />}
    {data && <>
      <div className="metrics">{metrics.map(item => <a className="metric" key={item.name} href={`#/${item.route}`}>
        <div className="metric-top"><span>{item.name}</span><div className={`metric-icon ${item.tone}`}><item.icon size={18} /></div></div>
        <strong>{item.value ?? '—'}</strong><small>{item.detail}</small>
      </a>)}</div>
      <div className="panels-overview">
        <Card title="Execution activity" description="Recorded outcomes across recent test runs"
          aside={<button className="icon-button" onClick={refresh} aria-label="Refresh overview"><RefreshCw size={16} /></button>}>
          {runsWithResults.length ? <div className="chart-body">
            <div className="chart-legend"><span><i className="chart-passed"/>Passed</span><span><i className="chart-failed"/>Failed</span><span><i className="chart-other"/>Other</span></div>
            <div className="chart">
              <div className="chart-axis"><span>{ceiling}</span><span>{Math.floor(ceiling / 2)}</span><span>0</span></div>
              <div className="chart-frame">
                <div className="chart-grid"><i /><i /><i /></div>
                {runsWithResults.map(run => {
                  const passed = count(run, 'passed'), failed = count(run, 'failed')
                  const other = Object.values(run.counts).reduce((a, b) => a + b, 0) - passed - failed
                  return <a href={`#/runs/${run.id}`} className="chart-column" key={run.id}
                    aria-label={`Run ${short(run.id)}: ${passed} passed, ${failed} failed, ${other} other`}>
                    <div className="chart-stack" title={`${passed} passed · ${failed} failed · ${other} other`}>
                      <i className="chart-passed" style={{ height: `${passed / ceiling * 100}%` }} />
                      <i className="chart-failed" style={{ height: `${failed / ceiling * 100}%` }} />
                      <i className="chart-other" style={{ height: `${other / ceiling * 100}%` }} />
                    </div>
                    <span>{new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' }).format(new Date(run.queued_at))}</span>
                  </a>
                })}
              </div>
            </div>
          </div> : <Empty title="Execution activity will appear here" text="Queue an approved test run to collect browser outcomes." />}
        </Card>
        <Card title="Latest finished run" description={latest ? `Run ${short(latest.id)} · ${date(latest.finished_at)}` : undefined}
          aside={latest && <Badge value={latest.state} />} className="latest-card">
          {latest ? <div className="latest-body">
            <strong>{percent(passRate(latest))}</strong><span>Pass rate</span>
            <div className="progress-bar" aria-label={`${percent(passRate(latest))} passed`}
              ><i style={{ width: `${(passRate(latest) ?? 0) * 100}%` }} /></div>
            <dl><div><dt><i className="chart-passed" /> Passed</dt><dd>{count(latest,'passed')}</dd></div>
              <div><dt><i className="chart-failed" /> Failed</dt><dd>{count(latest,'failed')}</dd></div>
              <div><dt><i className="chart-other" /> Errors</dt><dd>{count(latest,'errored')}</dd></div></dl>
            <a className="text-link" href={`#/runs/${latest.id}`}>Inspect run <ArrowRight size={15}/></a>
          </div> : <Empty title="No finished runs" text="Results appear once the browser worker finishes a run." />}
        </Card>
      </div>
      <Card title="Recent test runs" description="Latest scheduled browser executions" aside={<a className="text-link" href="#/runs">View all runs <ArrowRight size={15} /></a>}>
        {data.recent_runs.length ? <Table headings={['Run', 'Status', 'Passed', 'Failed', 'Queued', '']}>
          {data.recent_runs.slice(0, 5).map(run => <tr key={run.id}><td><strong>Run {short(run.id)}</strong></td>
            <td><Badge value={run.state} /></td><td>{count(run, 'passed')}</td><td>{count(run, 'failed')}</td>
            <td>{date(run.queued_at)}</td><td><RowLink text="Inspect" path={`runs/${run.id}`} /></td></tr>)}
        </Table> : <Empty title="No scheduled runs" />}
      </Card>
    </>}
  </>
}
