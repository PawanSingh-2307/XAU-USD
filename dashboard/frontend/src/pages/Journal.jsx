import { useEffect, useState } from 'react'
import { api } from '../services/api'

export default function Journal() {
  const [journal, setJournal] = useState(null)
  useEffect(() => {
    let running = true, timer
    const poll = async () => {
      try {
        const result = await api.get('/api/execution-journal')
        if (running) setJournal(Array.isArray(result.data?.requests) ? result.data : null)
      } catch {
        if (running) setJournal(null)
      } finally {
        if (running) timer = setTimeout(poll, 5000)
      }
    }
    poll()
    return () => { running = false; clearTimeout(timer) }
  }, [])
  return <section><h2>Execution journal</h2>
    {!journal ? <p>Local journal unavailable.</p> : <>
      <p>{journal.mode} · SQLite records as of {journal.observed_at}</p>
      <p>Active reservations: {journal.reservations} · Reserved risk (account currency): {journal.reserved_risk}</p>
      <p>{journal.entries_blocked_by_request ? 'Request reconciliation required.' : 'No unresolved request reported.'}</p>
      <table><caption>Most recent 100 submission requests</caption>
        <thead><tr>{['Request', 'Time (UTC)', 'Symbol', 'Lots', 'Order', 'State'].map(t => <th key={t}>{t}</th>)}</tr></thead>
        <tbody>{journal.requests.map(r => <tr key={r.id}><td>{r.id}</td><td>{r.at}</td><td>{r.symbol}</td>
          <td>{r.volume}</td><td>{r.ticket ?? 'Unknown'}</td><td>{r.status}</td></tr>)}</tbody>
      </table>
    </>}
  </section>
}
