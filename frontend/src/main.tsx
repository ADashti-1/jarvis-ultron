import React from 'react'
import ReactDOM from 'react-dom/client'
import { App } from './App'
import { DynamicIsland } from './island/DynamicIsland'
import './index.css'

const isIslandWindow =
  window.location.hash === '#island' || window.ultronDesktop?.windowRole === 'island'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>{isIslandWindow ? <DynamicIsland /> : <App />}</React.StrictMode>
)
