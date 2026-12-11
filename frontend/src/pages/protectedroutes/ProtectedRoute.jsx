import { useEffect, useState } from 'react'
import { Navigate } from 'react-router-dom'
import API_BASE from '../../config'
import authFetch from '../../authFetch'

const ProtectedRoute = ({ children }) => {

    const hasToken = Boolean(localStorage.getItem("access_token"))
    const [isAuthenticated, setIsAuth] = useState(hasToken ? null : false)

    useEffect(() => {
        if (!hasToken) return
        let active = true
        const checkAuth = async () => {
            try {
                const res = await authFetch(`${API_BASE}/me`)
                if (res.status === 401) {
                    localStorage.removeItem("access_token")
                }
                if (active) {
                    setIsAuth(res.ok)
                }
            } catch {
                if (active) {
                    setIsAuth(false)
                }
            }
        }
        checkAuth()
        return () => { active = false }
    }, [hasToken])

    if (isAuthenticated === null) {
        return <div className="flex justify-center items-center min-h-screen bg-[#0B0D11] text-gray-400">Loading...</div>
    }
    return isAuthenticated ? children : <Navigate to="/login" replace />
}

export default ProtectedRoute

