import { useState, useEffect } from 'react'

export function useLiveUpdate() {
  const [liveData, setLiveData] = useState({
    tick: null,
    account: null,
    positions: [],
    botState: 'stopped'
  })

  useEffect(() => {
    const onTick = ({detail:d}) => setLiveData({tick:d.tick,account:d.account,positions:d.positions,botState:d.bot_state})
    window.addEventListener('live-update', onTick)
    return () => window.removeEventListener('live-update', onTick)
  }, [])
  return liveData
}