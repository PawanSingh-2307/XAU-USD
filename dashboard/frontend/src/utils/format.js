export function formatCurrency(value) {
  if (value === null || value === undefined) return 'Unavailable'
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  }).format(value)
}

export function formatNumber(value, decimals = 2) {
  if (value === null || value === undefined) return 'Unavailable'
  return new Intl.NumberFormat('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals
  }).format(value)
}

export function formatPips(value) {
  if (value === null || value === undefined) return 'Unavailable'
  return `${value.toFixed(1)} pips`
}

export function formatPercent(value, decimals = 1) {
  if (value === null || value === undefined) return 'Unavailable'
  return `${value.toFixed(decimals)}%`
}

export function formatDateTime(dateString) {
  if (!dateString) return 'N/A'
  if (!/(Z|[+-]\d{2}:\d{2})$/i.test(dateString)) return String(dateString) + ' (zone unverified)'
  return new Date(dateString).toLocaleString('en-GB', {
    timeZone: 'UTC', timeZoneName: 'short',
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  })
}

export function formatDuration(hours) {
  if (hours === null || hours === undefined) return 'N/A'
  if (hours < 1) return `${Math.round(hours * 60)}m`
  if (hours < 24) return `${hours.toFixed(1)}h`
  return `${(hours / 24).toFixed(1)}d`
}