import React, { useState, useEffect } from 'react'
import { Routes, Route, Link, useNavigate } from 'react-router-dom'
import { Layout, Header, Sidebar, Content, Footer } from './components/Layout'
import Dashboard from './pages/Dashboard'
import Positions from './pages/Positions'
import History from './pages/History'
import Performance from './pages/Performance'
import Backtesting from './pages/Backtesting'
import Settings from './pages/Settings'
import Journal from './pages/Journal'
import { useWebSocket } from './services/websocket'
import { api } from './services/api'

function App() {
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [systemStatus, setSystemStatus] = useState(null)
  const [signedIn, setSignedIn] = useState(Boolean(sessionStorage.getItem('dashboard_token')))
  const [loginError, setLoginError] = useState('')
  const login = async (event) => {
    event.preventDefault()
    const input = event.currentTarget.elements.secret
    const token = input.value.trim()
    input.value = ''
    if (!token) return
    try {
      const response = await fetch('/api/operator-session', {
        headers: { Authorization: 'Bearer ' + token }, redirect: 'error', cache: 'no-store'
      })
      if (!response.ok || (await response.json()).authenticated !== true) throw new Error()
      sessionStorage.setItem('dashboard_token', token)
      setSignedIn(true)
      setLoginError('')
    } catch {
      setLoginError('Sign-in failed. Check the local API and operator token.')
    }
  }
  useEffect(() => {
    const logout = () => { setSignedIn(false); setSystemStatus(null) }
    window.addEventListener('operator-signed-out', logout)
    return () => window.removeEventListener('operator-signed-out', logout)
  }, [])
  const navigate = useNavigate()

  // WebSocket for live updates
  const { lastMessage } = useWebSocket(new URL('/ws', window.location.href.replace(/^http/, 'ws')).href, {
    onMessage: (data) => {
      if (data.type === 'live_update') {
        // Update global state with live data
        window.dispatchEvent(new CustomEvent('live-update', { detail: data }))
      }
    }
  })

  // Fetch initial status
  useEffect(() => {
    const fetchStatus = async () => {
      try {
        const res = await api.get('/api/status')
        setSystemStatus(res.data)
      } catch (err) {
        setSystemStatus(null)
      }
    }
    if (!signedIn) return
    fetchStatus()
    const interval = setInterval(fetchStatus, 10000)
    return () => clearInterval(interval)
  }, [signedIn])

  const menuItems = [
    { path: '/', label: 'Dashboard', icon: 'layout-dashboard' },
    { path: '/positions', label: 'Positions', icon: 'chart-candlestick' },
    { path: '/history', label: 'History', icon: 'history' },
    { path: '/performance', label: 'Performance', icon: 'bar-chart-2' },
    { path: '/backtesting', label: 'Backtesting', icon: 'flask-conical' },
    { path: '/journal', label: 'Execution journal', icon: 'history' },
    { path: '/settings', label: 'Settings', icon: 'settings' }
  ]

  return (
    <Layout sidebarOpen={sidebarOpen} setSidebarOpen={setSidebarOpen}>
      <Header systemStatus={systemStatus} onMenuClick={() => setSidebarOpen(!sidebarOpen)} />
      <Sidebar open={sidebarOpen} items={menuItems} />
      <Content>
        {!signedIn && <form onSubmit={login}><label>Operator token <input name="secret" type="password" autoComplete="off" required /></label>
          <button type="submit">Sign in</button><p role="status">{loginError || 'Disconnected. Sign in to view the local trading journal.'}</p></form>}
        {signedIn && <button onClick={() => { sessionStorage.removeItem('dashboard_token'); window.location.reload() }}>Sign out</button>}
        {signedIn && <Routes>
          <Route path="/" element={<Dashboard status={systemStatus} />} />
          <Route path="/positions" element={<Positions />} />
          <Route path="/history" element={<History />} />
          <Route path="/performance" element={<Performance />} />
          <Route path="/backtesting" element={<Backtesting />} />
          <Route path="/journal" element={<Journal />} />
          <Route path="/settings" element={<Settings />} />
        </Routes>}
      </Content>
      <Footer />
    </Layout>
  )
}

export default App