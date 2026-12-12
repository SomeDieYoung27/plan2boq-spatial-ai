import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { brand, siteUrl } from './src/config/brand';

/** Injects brand.ts values into index.html so SEO metadata stays in one place. */
function brandHtml(): Plugin {
  const tokens: Record<string, string> = {
    BRAND_NAME: brand.name,
    BRAND_LEGAL_NAME: brand.legalName,
    BRAND_TAGLINE: brand.tagline,
    BRAND_DESCRIPTION: brand.description,
    BRAND_EMAIL: brand.contactEmail,
    SITE_URL: siteUrl,
  };
  const escape = (v: string) =>
    v.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return {
    name: 'brand-html',
    transformIndexHtml(html) {
      return html.replace(/%(\w+)%/g, (m, key: string) => (key in tokens ? escape(tokens[key]) : m));
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), brandHtml()],
  build: {
    target: 'es2020',
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        manualChunks: { three: ['three'] },
      },
    },
  },
});
