import { NavLink } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'

// Shared top bar used by all three interfaces.
export default function Shell({ title, children }) {
  const { user, logout } = useAuth()
  const link = ({ isActive }) =>
    `px-3 py-1.5 rounded-md text-sm ${isActive ? 'bg-brand-50 text-brand-700 font-medium' : 'text-slate-600 hover:bg-slate-100'}`
  return (
    <div className="min-h-screen flex flex-col">
      <header className="h-14 bg-white border-b border-slate-200 flex items-center px-5 gap-4">
        <div className="flex items-center gap-2 font-semibold">
          <span className="w-7 h-7 rounded-lg bg-brand-600 text-white grid place-items-center text-sm">S</span>
          SupportIQ <span className="text-slate-400 font-normal">· {title}</span>
        </div>
        <nav className="flex gap-1 ml-4">
          {user?.role === 'customer' && <NavLink to="/chat" className={link}>Support chat</NavLink>}
          {(user?.role === 'agent' || user?.role === 'admin') && <NavLink to="/agent" className={link}>Agent inbox</NavLink>}
          {user?.role === 'admin' && <NavLink to="/admin" className={link}>Analytics</NavLink>}
        </nav>
        <div className="ml-auto flex items-center gap-3 text-sm">
          <span className="text-slate-600">{user?.name} <span className="text-slate-400">({user?.role})</span></span>
          <button onClick={logout} className="px-3 py-1.5 rounded-md border border-slate-200 hover:bg-slate-50">Log out</button>
        </div>
      </header>
      <main className="flex-1 min-h-0">{children}</main>
    </div>
  )
}
