import React, { useEffect, useState } from 'react'
import { api } from '../services/api'

export default function Settings() {
  const [settings, setSettings] = useState(null)
  const [message, setMessage] = useState('')
  useEffect(() => {
    api.get('/api/operator-config').then(r => setSettings(r.data))
      .catch(() => setMessage('Active configuration unavailable.'))
  }, [])
  const revoke = async () => {
    if (!window.confirm('Revoke this LIVE session? Automated management will also stop. Supervise any remaining positions in the terminal.')) return
    try {
      await api.post('/api/control/revoke_live')
      setMessage('Console grant revoked. Verify positions in the terminal.')
    } catch { setMessage('Revocation could not be verified. Check the agent and terminal.') }
  }
  return <section><h2>Operator configuration</h2>
    <p>Active settings are read from the agent configuration. Edit the reviewed host configuration and restart to change them.</p>
    <p role="status">{message}</p>
    {settings?.trading?.mode === 'LIVE' && <button className="btn" onClick={revoke}>Revoke LIVE session</button>}
    {settings && Object.entries(settings).map(([section, values]) => <article className="card" key={section}>
      <h3>{section}</h3><dl>{Object.entries(values).map(([key,value]) =>
        <React.Fragment key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd></React.Fragment>)}</dl>
    </article>)}
  </section>
}
