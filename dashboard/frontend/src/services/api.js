import axios from 'axios'

const TOKEN_KEY = 'dashboard_token'

function getToken() {
  return sessionStorage.getItem(TOKEN_KEY) || null
}

const api = axios.create({
  baseURL: window.location.origin,
  timeout: 10000,
  headers: {
    'Content-Type': 'application/json'
  }
})

api.interceptors.request.use(config => {
  const token = getToken()
  if (!token) {
    return Promise.reject(new Error('Dashboard token required'))
  }
  config.headers.Authorization = `Bearer ${token}`
  return config
})

api.interceptors.response.use(
  response => response,
  error => {
    if (error.response?.status === 401) {
      sessionStorage.removeItem(TOKEN_KEY)
      window.dispatchEvent(new Event('operator-signed-out'))
    }
    console.error('API Error:', error.response?.data || error.message)
    return Promise.reject(error)
  }
)

export { api }