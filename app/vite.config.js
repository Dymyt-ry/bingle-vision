import { resolve } from 'node:path';
import { defineConfig } from 'vite';

// The audit service runs on HTTPS (self-signed) so phones allow the camera.
const api = { target: 'https://127.0.0.1:4181', secure: false };

export default defineConfig({
  base: './',
  build: {
    rollupOptions: {
      input: {
        office: resolve(import.meta.dirname, 'index.html'),
        scan: resolve(import.meta.dirname, 'scan.html'),
      },
    },
  },
  server: { proxy: { '/api': api, '/docs': api, '/openapi.json': api } },
  preview: { proxy: { '/api': api, '/docs': api, '/openapi.json': api } },
});
