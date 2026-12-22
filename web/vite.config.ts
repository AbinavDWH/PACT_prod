import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  define: {
    // amazon-cognito-identity-js expects global in some browser bundles
    global: 'globalThis',
  },
});
