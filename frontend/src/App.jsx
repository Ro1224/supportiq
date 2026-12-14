import { Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from './hooks/useAuth'
import Login from './pages/Login'
import CustomerChat from './pages/CustomerChat'
import AgentDashboard from './pages/AgentDashboard'
import AdminDashboard from './pages/AdminDashboard'

const HOME = { customer: '/chat', agent: '/agent', admin: '/admin' }

// Route guard: only lets in users whose role is allowed for the page.
function Protected({ roles, children }) {
  const { user } = useAuth()
  if (!user) return <Navigate to="/login" replace />
  if (!roles.includes(user.role)) return <Navigate to={HOME[user.role]} replace />
  return children
}

export default function App() {
  const { user } = useAuth()
  return (
    <Routes>
      <Route path="/login" element={user ? <Navigate to={HOME[user.role]} /> : <Login />} />
      <Route path="/chat" element={<Protected roles={['customer']}><CustomerChat /></Protected>} />
      <Route path="/agent" element={<Protected roles={['agent', 'admin']}><AgentDashboard /></Protected>} />
      <Route path="/admin" element={<Protected roles={['admin']}><AdminDashboard /></Protected>} />
      <Route path="*" element={<Navigate to={user ? HOME[user.role] : '/login'} replace />} />
    </Routes>
  )
}
