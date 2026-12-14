import { createContext, useContext, useState } from 'react'
import { api } from '../services/api'

// Keeps the logged-in user (token, role, name) in React state + localStorage.
const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(() => JSON.parse(localStorage.getItem('supportiq_user') || 'null'))

  async function login(email, password, staff = false) {
    const data = await api(staff ? '/auth/staff/login' : '/auth/login', { method: 'POST', body: { email, password } })
    const u = { token: data.access_token, role: data.role, name: data.name, id: data.user_id }
    localStorage.setItem('supportiq_user', JSON.stringify(u))
    setUser(u)
    return u
  }

  async function register(name, email, password) {
    const data = await api('/auth/register', { method: 'POST', body: { name, email, password } })
    const u = { token: data.access_token, role: data.role, name: data.name, id: data.user_id }
    localStorage.setItem('supportiq_user', JSON.stringify(u))
    setUser(u)
    return u
  }

  function logout() {
    localStorage.removeItem('supportiq_user')
    setUser(null)
  }

  return <AuthContext.Provider value={{ user, login, register, logout }}>{children}</AuthContext.Provider>
}

export const useAuth = () => useContext(AuthContext)
