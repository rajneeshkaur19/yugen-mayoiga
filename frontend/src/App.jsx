import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from './context/AuthContext'
import ProtectedRoute from './components/ProtectedRoute'
import { useLanguage } from './context/LanguageContext'
import ErrorBoundary from './components/ErrorBoundary'

const LandingPage = lazy(() => import('./pages/Landing/LandingPage'))
const LoginPage = lazy(() => import('./pages/LoginPage'))
const RegisterPage = lazy(() => import('./pages/RegisterPage'))
const ForgotPasswordPage = lazy(() => import('./pages/ForgotPasswordPage'))
const ResetPasswordPage = lazy(() => import('./pages/ResetPasswordPage'))
const DashboardPage = lazy(() => import('./pages/DashboardPage'))
const CreateStoryPage = lazy(() => import('./pages/CreateStoryPage'))
const StoryReaderPage = lazy(() => import('./pages/StoryReaderPage'))

function RouteLoadingFallback() {
  const { t } = useLanguage()

  return (
    <main
      className="route-loading-screen"
      role="status"
      aria-live="polite"
    >
      <span className="route-loading-star" aria-hidden="true" />
      <span>{t.ui.enteringSanctuary}</span>
    </main>
  )
}

function RootRoute() {
  const { user, loading } = useAuth()
  const { t } = useLanguage()

  if (loading) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-[#101317] text-sm text-[#858A8D]">
        <div className="flex items-center gap-3">
          <div className="h-2 w-2 rounded-full bg-[#A33B42] animate-ping" />
          <span>{t.ui.enteringSanctuary}</span>
        </div>
      </main>
    )
  }

  if (user) {
    return <Navigate to="/dashboard" replace />
  }

  return <LandingPage />
}

export default function App() {
  return (
    <ErrorBoundary>
      <Suspense fallback={<RouteLoadingFallback />}>
        <Routes>
          <Route path="/" element={<RootRoute />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
          <Route path="/reset-password" element={<ResetPasswordPage />} />
          <Route path="/dashboard" element={<ProtectedRoute><DashboardPage /></ProtectedRoute>} />
          <Route path="/stories/new" element={<ProtectedRoute><CreateStoryPage /></ProtectedRoute>} />
          <Route path="/stories/:storyId" element={<ProtectedRoute><StoryReaderPage /></ProtectedRoute>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </ErrorBoundary>
  )
}
