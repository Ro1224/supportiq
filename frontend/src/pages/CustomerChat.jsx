import { useEffect, useRef, useState } from 'react'
import Shell from '../components/Shell'
import Badge from '../components/Badge'
import { api } from '../services/api'
import { useAuth } from '../hooks/useAuth'

const QUICK = ['Where is my order?', 'What is your refund policy?', 'Can I cancel my order?', 'I want to speak to a human']

function Bubble({ m, onAction, actionBusy }) {
  const mine = m.sender === 'customer'
  const meta = m.meta || {}
  if (m.sender === 'system') {
    return <div className="text-center text-xs text-slate-500 my-2">{m.message}</div>
  }
  return (
    <div className={`flex ${mine ? 'justify-end' : 'justify-start'} mb-3`}>
      <div className="max-w-[75%]">
        {m.sender === 'agent' && <div className="text-xs text-violet-600 mb-1">Human agent · {meta.agent_name}</div>}
        <div className={`px-4 py-2.5 rounded-2xl text-sm whitespace-pre-wrap ${mine ? 'bg-brand-600 text-white rounded-br-sm'
          : m.sender === 'agent' ? 'bg-violet-50 border border-violet-200 rounded-bl-sm' : 'bg-white border border-slate-200 rounded-bl-sm'}`}>
          {m.message}
        </div>
        {meta.citations?.length > 0 && (
          <div className="mt-1 flex flex-wrap gap-1">
            {dedupe(meta.citations).map((c) => (
              <span key={c} className="text-[11px] bg-slate-100 text-slate-600 px-2 py-0.5 rounded-full">📄 {c}</span>
            ))}
          </div>
        )}
        {meta.pending_action && (
          <div className="mt-2 flex gap-2">
            <button disabled={actionBusy} onClick={() => onAction(meta.pending_action.action_id, true)}
              className="text-xs px-3 py-1.5 rounded-lg bg-red-600 text-white hover:bg-red-700 disabled:opacity-50">
              Yes, cancel {meta.pending_action.order_id}
            </button>
            <button disabled={actionBusy} onClick={() => onAction(meta.pending_action.action_id, false)}
              className="text-xs px-3 py-1.5 rounded-lg border border-slate-300 hover:bg-slate-50 disabled:opacity-50">
              No, keep it
            </button>
          </div>
        )}
        {!mine && meta.tools_used?.length > 0 && (
          <div className="text-[10px] text-slate-400 mt-1">tools: {meta.tools_used.join(', ')}</div>
        )}
      </div>
    </div>
  )
}

const dedupe = (cits) => [...new Set(cits.map((c) => `${c.title.replace('ShopEase ', '')} › ${c.section}`))]

export default function CustomerChat() {
  const { user } = useAuth()
  const [messages, setMessages] = useState([])
  const [conversationId, setConversationId] = useState(null)
  const [status, setStatus] = useState('active')
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [orders, setOrders] = useState([])
  const [rating, setRating] = useState(null)
  const [error, setError] = useState('')
  const endRef = useRef(null)

  const loadOrders = () => api('/orders', { token: user.token }).then(setOrders).catch(() => {})
  useEffect(() => { loadOrders() }, [])
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, busy])

  // While a human handles the chat, poll for their replies every 4 seconds.
  useEffect(() => {
    if (!conversationId || !['awaiting_human', 'human_active'].includes(status)) return
    const t = setInterval(async () => {
      const h = await api(`/chat/history/${conversationId}`, { token: user.token })
      setMessages(h.messages)
      setStatus(h.status)
    }, 4000)
    return () => clearInterval(t)
  }, [conversationId, status])

  async function send(text) {
    if (!text.trim() || busy) return
    setError('')
    setInput('')
    setMessages((ms) => [...ms, { message_id: `tmp-${Date.now()}`, sender: 'customer', message: text, meta: {} }])
    setBusy(true)
    try {
      const r = await api('/chat/message', { method: 'POST', token: user.token, body: { message: text, conversation_id: conversationId } })
      setConversationId(r.conversation_id)
      setStatus(r.conversation_status)
      setMessages((ms) => [...ms, {
        message_id: r.message_id, sender: r.sender, message: r.text,
        meta: { citations: r.citations, pending_action: r.pending_action, tools_used: r.tools_used },
      }])
      if (r.tools_used.some((t) => t.startsWith('cancel'))) loadOrders()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function answerAction(actionId, confirm) {
    setBusy(true)
    try {
      const r = await api(`/chat/actions/${actionId}`, { method: 'POST', token: user.token, body: { confirm } })
      // Remove the buttons from the message that offered them, then append the result.
      setMessages((ms) => [
        ...ms.map((m) => (m.meta?.pending_action?.action_id === actionId ? { ...m, meta: { ...m.meta, pending_action: null } } : m)),
        { message_id: `c-${Date.now()}`, sender: 'customer', message: confirm ? 'Yes, confirm.' : 'No, keep my order.', meta: {} },
        { message_id: r.message_id, sender: 'ai', message: r.text, meta: {} },
      ])
      loadOrders()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function rate(n) {
    if (!conversationId) return
    await api(`/chat/${conversationId}/rating`, { method: 'POST', token: user.token, body: { rating: n } })
    setRating(n)
  }

  function newChat() {
    setMessages([]); setConversationId(null); setStatus('active'); setRating(null)
  }

  return (
    <Shell title="ShopEase Support">
      <div className="h-[calc(100vh-3.5rem)] grid grid-cols-[1fr_320px]">
        <section className="flex flex-col min-h-0">
          <div className="px-6 py-3 border-b border-slate-200 bg-white flex items-center gap-3">
            <div className="w-9 h-9 rounded-full bg-brand-100 grid place-items-center">🤖</div>
            <div>
              <div className="font-medium text-sm">ShopEase Assistant</div>
              <div className="text-xs text-slate-500">
                {status === 'awaiting_human' ? 'Waiting for a human agent…' : status === 'human_active' ? 'A human agent is handling this chat' : 'Online · usually replies instantly'}
              </div>
            </div>
            {conversationId && <Badge value={status} />}
            <button onClick={newChat} className="ml-auto text-xs px-3 py-1.5 border border-slate-200 rounded-lg hover:bg-slate-50">New chat</button>
          </div>

          <div className="flex-1 overflow-y-auto px-6 py-5">
            {messages.length === 0 && (
              <div className="max-w-md">
                <div className="bg-white border border-slate-200 rounded-2xl px-4 py-3 text-sm mb-3">
                  Hi {user.name.split(' ')[0]}! 👋 I'm your ShopEase assistant. I can track orders, explain our policies, and help with returns, refunds and cancellations.
                </div>
                <div className="flex flex-wrap gap-2">
                  {QUICK.map((q) => (
                    <button key={q} onClick={() => send(q)} className="text-sm px-3 py-1.5 rounded-full border border-brand-500 text-brand-700 hover:bg-brand-50">{q}</button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((m) => <Bubble key={m.message_id} m={m} onAction={answerAction} actionBusy={busy} />)}
            {busy && <div className="text-sm text-slate-400 mb-3">Assistant is typing…</div>}
            <div ref={endRef} />
          </div>

          {conversationId && messages.length > 2 && (
            <div className="px-6 py-2 text-xs text-slate-500 flex items-center gap-2 border-t border-slate-100 bg-white">
              {rating ? <>Thanks for rating this conversation {'★'.repeat(rating)}</> : <>
                How was this conversation?
                {[1, 2, 3, 4, 5].map((n) => <button key={n} onClick={() => rate(n)} className="text-amber-400 hover:scale-110 text-base">★</button>)}
              </>}
            </div>
          )}
          {error && <div className="px-6 py-2 text-sm text-red-600 bg-red-50">{error}</div>}
          <form onSubmit={(e) => { e.preventDefault(); send(input) }} className="p-4 border-t border-slate-200 bg-white flex gap-2">
            <input value={input} onChange={(e) => setInput(e.target.value)} maxLength={2000}
              placeholder="Type your message…" className="flex-1 border border-slate-200 rounded-xl px-4 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-brand-500" />
            <button disabled={busy || !input.trim()} className="bg-brand-600 hover:bg-brand-700 text-white px-5 rounded-xl text-sm font-medium disabled:opacity-50">Send</button>
          </form>
        </section>

        <aside className="border-l border-slate-200 bg-white p-5 overflow-y-auto">
          <h2 className="font-medium mb-3">Your orders</h2>
          <div className="space-y-2">
            {orders.map((o) => (
              <div key={o.order_id} className="border border-slate-200 rounded-xl p-3 text-sm">
                <div className="flex justify-between items-center mb-1">
                  <span className="font-medium">{o.order_id}</span><Badge value={o.status} />
                </div>
                <div className="text-slate-600 text-xs">{o.items.join(', ')}</div>
                <div className="text-slate-400 text-xs mt-1">${o.total_amount.toFixed(2)} · ordered {o.ordered_on}</div>
                <button onClick={() => send(`What's the status of ${o.order_id}?`)} className="text-xs text-brand-600 mt-1 hover:underline">Ask about this order</button>
              </div>
            ))}
          </div>
        </aside>
      </div>
    </Shell>
  )
}
