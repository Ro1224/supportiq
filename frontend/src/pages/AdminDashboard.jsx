import { useEffect, useState } from 'react'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import Shell from '../components/Shell'
import { api } from '../services/api'
import { useAuth } from '../hooks/useAuth'

const AI = '#6366f1'
const HUMAN = '#f59e0b'

function Kpi({ label, value, sub }) {
  return (
    <div className="bg-white rounded-2xl border border-slate-200 p-4">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="text-2xl font-semibold mt-1">{value}</div>
      {sub && <div className="text-xs text-slate-400 mt-0.5">{sub}</div>}
    </div>
  )
}

function Card({ title, children, className = '' }) {
  return (
    <div className={`bg-white rounded-2xl border border-slate-200 p-4 ${className}`}>
      <h3 className="text-sm font-medium mb-3">{title}</h3>
      {children}
    </div>
  )
}

const pretty = (s) => s.replaceAll('_', ' ')

export default function AdminDashboard() {
  const { user } = useAuth()
  const [days, setDays] = useState(14)
  const [data, setData] = useState(null)
  const [docs, setDocs] = useState([])
  const [upload, setUpload] = useState('')

  const loadDocs = () => api('/knowledge', { token: user.token }).then(setDocs)
  useEffect(() => { api(`/admin/analytics?days=${days}`, { token: user.token }).then(setData) }, [days])
  useEffect(() => { loadDocs() }, [])

  async function onUpload(e) {
    const file = e.target.files[0]
    if (!file) return
    const form = new FormData()
    form.append('file', file)
    setUpload('Uploading…')
    try {
      const r = await api('/knowledge/upload', { method: 'POST', token: user.token, form })
      setUpload(`Indexed "${r.title}" into ${r.chunks} chunks.`)
      loadDocs()
    } catch (err) { setUpload(err.message) }
    e.target.value = ''
  }

  if (!data) return <Shell title="Analytics"><p className="p-6 text-slate-400">Loading…</p></Shell>
  const k = data.kpis
  const axis = { fontSize: 11, fill: '#64748b' }

  return (
    <Shell title="Analytics">
      <div className="p-6 max-w-7xl mx-auto space-y-5">
        <div className="flex items-end">
          <div>
            <div className="text-xs font-semibold text-brand-600 tracking-wider">LAST {days} DAYS</div>
            <h1 className="text-2xl font-semibold">Support performance</h1>
          </div>
          <div className="ml-auto flex gap-1 bg-slate-100 p-1 rounded-lg">
            {[7, 14, 30].map((d) => (
              <button key={d} onClick={() => setDays(d)} className={`px-3 py-1 text-xs rounded-md ${days === d ? 'bg-white shadow-sm font-medium' : 'text-slate-500'}`}>{d} days</button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-7 gap-3">
          <Kpi label="Total conversations" value={k.total_conversations} />
          <Kpi label="AI-resolved" value={k.ai_resolved} sub={`${k.ai_resolution_rate}% without a human`} />
          <Kpi label="Escalated" value={k.escalated_tickets} sub={`${k.open_tickets} still open`} />
          <Kpi label="Avg response time" value={`${(k.avg_response_ms / 1000).toFixed(2)}s`} />
          <Kpi label="CSAT" value={k.csat ? `${k.csat}/5` : '—'} sub={`${k.csat_responses} ratings`} />
          <Kpi label="Resolution rate" value={`${k.resolution_rate}%`} />
          <Kpi label="Knowledge docs" value={docs.length} sub={`${docs.reduce((a, d) => a + d.chunks, 0)} chunks`} />
        </div>

        <div className="grid lg:grid-cols-3 gap-4">
          <Card title="Daily conversation volume · AI vs human resolution" className="lg:col-span-2">
            <ResponsiveContainer width="100%" height={260}>
              <AreaChart data={data.daily_volume}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="date" tick={axis} tickFormatter={(d) => d.slice(5)} />
                <YAxis tick={axis} allowDecimals={false} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Area type="monotone" dataKey="ai" stackId="1" name="Resolved by AI" stroke={AI} fill={AI} fillOpacity={0.25} />
                <Area type="monotone" dataKey="human" stackId="1" name="Escalated to human" stroke={HUMAN} fill={HUMAN} fillOpacity={0.3} />
              </AreaChart>
            </ResponsiveContainer>
          </Card>
          <Card title="Most common customer issues">
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={data.top_intents.map((d) => ({ ...d, intent: pretty(d.intent) }))} layout="vertical" margin={{ left: 20 }}>
                <XAxis type="number" tick={axis} allowDecimals={false} />
                <YAxis type="category" dataKey="intent" tick={axis} width={100} />
                <Tooltip />
                <Bar dataKey="count" fill={AI} radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </Card>
        </div>

        <div className="grid lg:grid-cols-3 gap-4">
          <Card title="Weekly ticket trend">
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={data.weekly_tickets}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="week" tick={axis} /><YAxis tick={axis} allowDecimals={false} /><Tooltip />
                <Bar dataKey="tickets" fill={HUMAN} radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </Card>
          <Card title="Escalation reasons">
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={data.escalation_reasons.map((d) => ({ ...d, reason: pretty(d.reason) }))} layout="vertical" margin={{ left: 20 }}>
                <XAxis type="number" tick={axis} allowDecimals={false} />
                <YAxis type="category" dataKey="reason" tick={axis} width={110} /><Tooltip />
                <Bar dataKey="count" fill="#ef4444" radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </Card>
          <Card title="Customer satisfaction trend (CSAT)">
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={data.csat_trend}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="week" tick={axis} /><YAxis domain={[1, 5]} tick={axis} /><Tooltip />
                <Line type="monotone" dataKey="csat" stroke="#10b981" strokeWidth={2} dot />
              </LineChart>
            </ResponsiveContainer>
          </Card>
        </div>

        <Card title="Knowledge base (RAG documents)">
          <div className="flex items-center gap-3 mb-3">
            <label className="text-xs px-3 py-1.5 rounded-lg bg-brand-600 text-white cursor-pointer hover:bg-brand-700">
              Upload PDF / MD / TXT
              <input type="file" accept=".pdf,.md,.txt" onChange={onUpload} className="hidden" />
            </label>
            <span className="text-xs text-slate-500">{upload}</span>
          </div>
          <table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-slate-500 border-b border-slate-100"><th className="py-2">Title</th><th>File</th><th>Chunks</th></tr></thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.document_id} className="border-b border-slate-50"><td className="py-2">{d.title}</td><td className="text-slate-500">{d.filename}</td><td>{d.chunks}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
    </Shell>
  )
}
