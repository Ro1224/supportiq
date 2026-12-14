import { useEffect, useState } from 'react'
import Shell from '../components/Shell'
import Badge from '../components/Badge'
import { api } from '../services/api'
import { useAuth } from '../hooks/useAuth'

const FILTERS = [['open', 'Open'], ['in_progress', 'In progress'], ['resolved', 'Resolved'], ['', 'All']]
const time = (t) => new Date(t).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })

export default function AgentDashboard() {
  const { user } = useAuth()
  const [filter, setFilter] = useState('open')
  const [tickets, setTickets] = useState([])
  const [selected, setSelected] = useState(null)
  const [conv, setConv] = useState(null)
  const [reply, setReply] = useState('')
  const [error, setError] = useState('')

  const load = () => api(`/tickets${filter ? `?status=${filter}` : ''}`, { token: user.token }).then(setTickets).catch((e) => setError(e.message))
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t) }, [filter])

  const loadConv = (t) => t.conversation_id
    ? api(`/agent/conversations/${t.conversation_id}`, { token: user.token }).then(setConv)
    : setConv(null)
  useEffect(() => {
    if (!selected) return
    loadConv(selected)
    const t = setInterval(() => loadConv(selected), 4000)
    return () => clearInterval(t)
  }, [selected?.ticket_id])

  async function update(body) {
    const t = await api(`/tickets/${selected.ticket_id}`, { method: 'PATCH', token: user.token, body })
    setSelected(t); load(); loadConv(t)
  }

  async function sendReply(e) {
    e.preventDefault()
    if (!reply.trim()) return
    await api(`/agent/conversations/${selected.conversation_id}/reply`, { method: 'POST', token: user.token, body: { message: reply } })
    setReply('')
    if (selected.status === 'open') await update({ assign_to_me: true })
    else loadConv(selected)
  }

  return (
    <Shell title="Agent inbox">
      <div className="h-[calc(100vh-3.5rem)] grid grid-cols-[360px_1fr_300px]">
        {/* Ticket list */}
        <section className="border-r border-slate-200 bg-white flex flex-col min-h-0">
          <div className="p-3 border-b border-slate-200 flex gap-1">
            {FILTERS.map(([v, l]) => (
              <button key={l} onClick={() => setFilter(v)}
                className={`px-3 py-1 rounded-md text-xs ${filter === v ? 'bg-brand-600 text-white' : 'bg-slate-100 text-slate-600'}`}>{l}</button>
            ))}
          </div>
          {error && <p className="text-xs text-red-600 p-3">{error}</p>}
          <div className="overflow-y-auto flex-1">
            {tickets.length === 0 && <p className="text-sm text-slate-400 p-4">No tickets here.</p>}
            {tickets.map((t) => (
              <button key={t.ticket_id} onClick={() => setSelected(t)}
                className={`w-full text-left px-4 py-3 border-b border-slate-100 hover:bg-slate-50 ${selected?.ticket_id === t.ticket_id ? 'bg-brand-50' : ''}`}>
                <div className="flex items-center gap-2 mb-1">
                  <span className="text-xs text-slate-400">#{t.ticket_id}</span>
                  <Badge value={t.priority} /><Badge value={t.status} />
                  <span className="ml-auto text-[11px] text-slate-400">{time(t.created_at)}</span>
                </div>
                <div className="text-sm font-medium truncate">{t.subject}</div>
                <div className="text-xs text-slate-500">{t.customer_name} · {t.category}{t.assigned_to ? ` · ${t.assigned_to}` : ''}</div>
              </button>
            ))}
          </div>
        </section>

        {/* Conversation */}
        <section className="flex flex-col min-h-0">
          {!selected ? <div className="grid place-items-center h-full text-slate-400 text-sm">Select a ticket</div> : <>
            <div className="px-5 py-3 border-b border-slate-200 bg-white">
              <div className="font-medium">#{selected.ticket_id} · {selected.subject}</div>
              <div className="text-xs text-slate-500 mt-0.5">{selected.customer_name} · conversation {selected.conversation_id ?? '—'}</div>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-3">
              {conv?.messages.map((m) => (
                <div key={m.message_id} className={`flex ${m.sender === 'customer' ? 'justify-start' : 'justify-end'}`}>
                  <div className={`max-w-[75%] rounded-2xl px-4 py-2 text-sm whitespace-pre-wrap ${
                    m.sender === 'customer' ? 'bg-white border border-slate-200'
                    : m.sender === 'agent' ? 'bg-violet-600 text-white'
                    : m.sender === 'system' ? 'bg-slate-100 text-slate-500 text-xs' : 'bg-brand-50 border border-brand-100'}`}>
                    <div className="text-[10px] uppercase tracking-wide opacity-60 mb-0.5">
                      {m.sender === 'ai' ? 'AI assistant' : m.sender}{m.intent ? ` · ${m.intent}` : ''}
                    </div>
                    {m.message}
                  </div>
                </div>
              ))}
              {!conv && <p className="text-sm text-slate-400">This ticket has no linked conversation.</p>}
            </div>
            {conv && selected.status !== 'resolved' && selected.status !== 'closed' && (
              <form onSubmit={sendReply} className="p-4 border-t border-slate-200 bg-white flex gap-2">
                <input value={reply} onChange={(e) => setReply(e.target.value)} placeholder="Reply to the customer…"
                  className="flex-1 border border-slate-200 rounded-xl px-4 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-violet-500" />
                <button className="bg-violet-600 text-white px-5 rounded-xl text-sm font-medium">Send</button>
              </form>
            )}
          </>}
        </section>

        {/* Details */}
        <aside className="border-l border-slate-200 bg-white p-5 overflow-y-auto text-sm">
          {selected && <>
            <h3 className="font-medium mb-2">Ticket details</h3>
            <dl className="grid grid-cols-[90px_1fr] gap-y-1.5 text-xs mb-4">
              <dt className="text-slate-500">Priority</dt><dd><Badge value={selected.priority} /></dd>
              <dt className="text-slate-500">Status</dt><dd><Badge value={selected.status} /></dd>
              <dt className="text-slate-500">Category</dt><dd>{selected.category}</dd>
              <dt className="text-slate-500">Order</dt><dd>{selected.order_id || '—'}</dd>
              <dt className="text-slate-500">Assignee</dt><dd>{selected.assigned_to || 'Unassigned'}</dd>
              <dt className="text-slate-500">Created by</dt><dd>{selected.created_by}</dd>
            </dl>
            {conv && <>
              <h3 className="font-medium mb-1">Customer</h3>
              <p className="text-xs text-slate-600 mb-4">{conv.customer.name} · {conv.customer.email}<br />{conv.customer.customer_id} · {conv.customer.total_orders} orders</p>
            </>}
            <h3 className="font-medium mb-1">AI summary</h3>
            <p className="text-xs text-slate-600 mb-4 whitespace-pre-wrap">{conv?.summary || selected.description}</p>
            <div className="flex flex-col gap-2">
              {!selected.assigned_to && <button onClick={() => update({ assign_to_me: true })} className="py-2 rounded-lg bg-brand-600 text-white text-xs">Assign to me</button>}
              <select value={selected.priority} onChange={(e) => update({ priority: e.target.value })} className="border border-slate-200 rounded-lg px-2 py-1.5 text-xs">
                {['low', 'medium', 'high', 'critical'].map((p) => <option key={p}>{p}</option>)}
              </select>
              {selected.status !== 'resolved' && <button onClick={() => update({ status: 'resolved' })} className="py-2 rounded-lg bg-emerald-600 text-white text-xs">Mark resolved</button>}
            </div>
          </>}
        </aside>
      </div>
    </Shell>
  )
}
