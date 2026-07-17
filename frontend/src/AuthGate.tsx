import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Lock, LogIn } from 'lucide-react'
import { getCurrentUser, login, logout, type AuthUser } from './api'

type AuthGateProps = {
  children: ReactNode
}

export default function AuthGate({ children }: AuthGateProps) {
  const [user, setUser] = useState<AuthUser | null>(null)
  const [checking, setChecking] = useState(true)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const checkSession = async () => {
    setChecking(true)
    try {
      const currentUser = await getCurrentUser()
      setUser(currentUser)
      setError('')
    } catch {
      setUser(null)
    } finally {
      setChecking(false)
    }
  }

  useEffect(() => {
    checkSession()

    const onExpired = () => {
      setUser(null)
      setError('')
    }

    window.addEventListener('sora-auth-expired', onExpired)
    return () => window.removeEventListener('sora-auth-expired', onExpired)
  }, [])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')

    try {
      const result = await login(email, password)
      setUser(result.user)
      setPassword('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Login failed')
    } finally {
      setBusy(false)
    }
  }

  const signOut = async () => {
    await logout()
    setUser(null)
  }

  useEffect(() => {
    if (!user) return
    ;(window as Window & { soraSignOut?: () => Promise<void> }).soraSignOut = signOut
    return () => {
      delete (window as Window & { soraSignOut?: () => Promise<void> }).soraSignOut
    }
  }, [user])

  if (checking) {
    return (
      <main className="auth-screen auth-screen-quiet">
        <p className="auth-connecting">connecting...</p>
      </main>
    )
  }

  if (!user) {
    return (
      <main className="auth-screen">
        <form className="auth-panel" onSubmit={submit}>
          <span className="auth-mark"><Lock size={30} /></span>
          <div className="auth-heading">
            <p>Sign in to continue.</p>
          </div>

          <label className="auth-field">
            <span>Email</span>
            <input
              autoComplete="email"
              inputMode="email"
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              required
            />
          </label>

          <label className="auth-field">
            <span>Password</span>
            <input
              autoComplete="current-password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>

          {error && <div className="auth-error">{error}</div>}

          <button className="auth-submit" type="submit" disabled={busy}>
            <LogIn size={18} />
            <span>{busy ? 'Signing in...' : 'Sign in'}</span>
          </button>
        </form>
      </main>
    )
  }

  return <>{children}</>
}
