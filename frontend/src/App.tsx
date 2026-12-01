import { BrowserRouter } from 'react-router-dom'
import { AppLayout } from './app/AppLayout'
import { useThemeSync } from './hooks/useThemeSync'

// The application is split by responsibility (docs/contexts/frontend.md):
// app/AppRoutes.tsx holds the routes and the legacy redirects, app/AppLayout.tsx
// the page around them, components/shell/ the sidebar, top bar and command palette.
// The query client's provider is in main.tsx; the router's is here, and the
// theme follows the person's choice and the system from here (useThemeSync).
export { LanguageSwitcher } from './components/shell/LanguageSwitcher'
export { activeItem } from './components/shell/navItems'

function App() {
  useThemeSync()
  return (
    <BrowserRouter>
      <AppLayout />
    </BrowserRouter>
  )
}

export default App
