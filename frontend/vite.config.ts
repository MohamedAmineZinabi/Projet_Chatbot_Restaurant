import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react-swc'

export default defineConfig(({ mode }) => {
  // Seul BACKEND_PORT est lu ici ; rien du .env racine n'est injecté dans le bundle.
  const { BACKEND_PORT = '8010' } = loadEnv(mode, '..', 'BACKEND_')
  const backend = `http://127.0.0.1:${BACKEND_PORT}`

  return {
    plugins: [react()],
    server: {
      host: 'localhost',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': backend,
        '/ws': { target: backend, ws: true },
      },
    },
  }
})
