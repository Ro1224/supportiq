import { useState } from 'react'
import { useAuth } from '../hooks/useAuth'

const DEMO = [
  { label: 'Customer (Rahul)', email: 'rahul@example.com', staff: false },
  { label: 'Support agent', email: 'agent@shopease.com', staff: true },
  { label: 'Admin', email: 'admin@shopease.com', staff: true },
]

export default function Login() {
  const { login, register } = useAuth()
  const [mode, setMode] = useState('customer') // customer | staff | register
  const [form, setForm] = useState({ name: '', email: '', password: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      if (mode === 'register') await register(form.name, form.email, form.password)
      else await login(form.email, form.password, mode === 'staff')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const tab = (m, label) => (
    <button type="button" onClick={() => setMode(m)}
      className={`flex-1 py-2 text-sm rounded-md ${mode === m ? 'bg-white shadow-sm font-medium' : 'text-slate-500'}`}>
      {label}
    </button>
  )
  const input = 'w-full border border-slate-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand-500'

  return (
    <div className="min-h-screen grid place-items-center bg-gradient-to-br from-brand-50 to-slate-100 p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-xl p-8">
        <div className="flex items-center gap-2 mb-1">
          <span className="w-9 h-9 rounded-xl bg-brand-600 text-white grid place-items-center font-bold">S</span>
          <h1 className="text-xl font-semibold">SupportIQ</h1>
        </div>
        <p className="text-sm text-slate-500 mb-6">AI customer support for ShopEase</p>

        <div className="flex gap-1 bg-slate-100 p-1 rounded-lg mb-5">
          {tab('customer', 'Customer')}{tab('staff', 'Staff')}{tab('register', 'Sign up')}
        </div>

        <form onSubmit={submit} className="space-y-3">
          {mode === 'register' && (
            <input className={input} placeholder="Full name" value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          )}
          <input className={input} type="email" placeholder="Email" value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })} required />
          <input className={input} type="password" placeholder="Password" value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength={mode === 'register' ? 8 : 1} />
          {error && <p className="text-sm text-red-600">{error}</p>}
          <button disabled={busy} className="w-full bg-brand-600 hover:bg-brand-700 text-white rounded-lg py-2.5 text-sm font-medium disabled:opacity-60">
            {busy ? 'Please wait…' : mode === 'register' ? 'Create account' : 'Log in'}
          </button>
        </form>

        <div className="mt-6 border-t border-slate-100 pt-4">
          <p className="text-xs text-slate-500 mb-2">Demo accounts (password: <code>password123</code>)</p>
          <div className="flex flex-wrap gap-2">
            {DEMO.map((d) => (
              <button key={d.email} type="button"
                onClick={() => { setMode(d.staff ? 'staff' : 'customer'); setForm({ name: '', email: d.email, password: 'password123' }) }}
                className="text-xs px-2.5 py-1 rounded-full border border-slate-200 hover:bg-slate-50">
                {d.label}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
