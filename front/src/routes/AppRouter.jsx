import { Navigate, Route, Routes } from 'react-router-dom'
import { AccountsPage } from '../pages/AccountsPage'
import { ConnectPage } from '../pages/ConnectPage'
import { MovementDetailPage } from '../pages/MovementDetailPage'
import { MovementsPage } from '../pages/MovementsPage'
import { WorkspaceSetupPage } from '../pages/WorkspaceSetupPage'

export function AppRouter({ onClearTokenExpired }) {
  return (
    <Routes>
      <Route path="/" element={<ConnectPage onClearTokenExpired={onClearTokenExpired} />} />
      <Route path="/setup" element={<WorkspaceSetupPage />} />
      <Route path="/movements" element={<MovementsPage />} />
      <Route path="/movements/:id" element={<MovementDetailPage />} />
      <Route path="/accounts" element={<AccountsPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
